"""Read-only access to sources and how their syncs went.

omni-web writes `sources` and connector-manager writes `sync_runs`; omni-ai only
reads them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from asyncpg import Pool, Record

from .connection import get_db_pool


@dataclass(frozen=True)
class SourceStatus:
    id: str
    name: str
    source_type: str
    scope: str
    is_active: bool
    syncs_data: bool
    allows_writes: bool
    sync_interval_seconds: int | None
    last_success_at: datetime | None
    last_run_status: str | None
    last_run_at: datetime | None


@dataclass(frozen=True)
class SyncRun:
    sync_type: str
    trigger_type: str
    status: str
    started_at: datetime
    completed_at: datetime | None
    last_activity_at: datetime | None
    documents_scanned: int
    documents_processed: int
    documents_updated: int
    error_message: str | None


@dataclass(frozen=True)
class IndexingProblem:
    """Items a sync found that couldn't be added to the search index."""

    error_message: str | None
    items: int
    will_retry: bool
    last_seen_at: datetime


# A source the user may look at: their own, and the org's if they are an admin.
_VISIBLE = """
    s.is_deleted = false
    AND (
        (s.scope = 'user' AND s.created_by = $1)
        OR (s.scope = 'org' AND $2)
    )
"""

_SOURCE_STATUS = f"""
    SELECT s.id, s.name, s.source_type, s.scope, s.is_active, s.sync_interval_seconds,
           s.integration_type = 'connector'
               AND s.config->'sync_enabled' IS DISTINCT FROM 'false'::jsonb AS syncs_data,
           s.config->'read_only' IS NOT DISTINCT FROM 'false'::jsonb
               AND NOT (
                   -- Connector-manager keeps the tools of these servers to reading.
                   s.integration_type = 'remote_mcp'
                   AND s.config->>'auth_type' IS DISTINCT FROM 'oauth'
                   AND COALESCE(
                       s.connector_state->'oauth_check' @> jsonb_build_object(
                           'endpoint_url', s.config->'endpoint_url', 'offered', true
                       ),
                       false
                   )
               ) AS allows_writes,
           (
               SELECT MAX(completed_at) FROM sync_runs
               WHERE source_id = s.id AND status = 'completed'
           ) AS last_success_at,
           latest.status AS last_run_status,
           COALESCE(latest.completed_at, latest.started_at) AS last_run_at
    FROM sources s
    LEFT JOIN LATERAL (
        SELECT status, started_at, completed_at FROM sync_runs
        WHERE source_id = s.id AND sync_type <> 'realtime'
        ORDER BY started_at DESC
        LIMIT 1
    ) latest ON true
    WHERE {_VISIBLE}
"""


class SourceSyncsRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def list_visible(self, user_id: str, *, is_admin: bool) -> list[SourceStatus]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"{_SOURCE_STATUS} ORDER BY s.name, s.id", user_id, is_admin
        )
        return [_source_status(row) for row in rows]

    async def find_visible(
        self, source_id: str, user_id: str, *, is_admin: bool
    ) -> SourceStatus | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            f"{_SOURCE_STATUS} AND s.id = $3", user_id, is_admin, source_id
        )
        return _source_status(row) if row else None

    async def recent_runs(self, source_id: str, limit: int) -> list[SyncRun]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            """
            SELECT sync_type, trigger_type, status, started_at, completed_at,
                   last_activity_at, documents_scanned, documents_processed,
                   documents_updated, error_message
            FROM sync_runs
            WHERE source_id = $1
            ORDER BY started_at DESC
            LIMIT $2
            """,
            source_id,
            limit,
        )
        return [SyncRun(**dict(row)) for row in rows]

    async def failures_in_a_row(self, source_id: str) -> int:
        """Counts the runs that hold back automatic syncs, like connector-manager's
        `current_unsuccessful_streak`: runs the user started don't count."""
        pool = await self._get_pool()
        return await pool.fetchval(
            """
            SELECT COUNT(*) FROM sync_runs
            WHERE source_id = $1 AND sync_type <> 'realtime'
              AND status IN ('failed', 'cancelled') AND trigger_type <> 'manual'
              AND started_at > COALESCE(
                  (
                      SELECT MAX(started_at) FROM sync_runs
                      WHERE source_id = $1 AND sync_type <> 'realtime'
                        AND status = 'completed'
                  ),
                  '-infinity'
              )
            """,
            source_id,
        )

    async def items_waiting(self, source_id: str) -> int:
        """How many synced items are still to be added to the search index."""
        pool = await self._get_pool()
        return await pool.fetchval(
            """
            SELECT COUNT(*) FROM connector_events_queue
            WHERE source_id = $1 AND status IN ('pending', 'processing')
            """,
            source_id,
        )

    async def indexing_problems(
        self, source_id: str, limit: int
    ) -> list[IndexingProblem]:
        """The most common reasons items failed, as far back as the queue keeps them."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            """
            SELECT error_message, COUNT(*) AS items, status = 'failed' AS will_retry,
                   MAX(COALESCE(processed_at, created_at)) AS last_seen_at
            FROM connector_events_queue
            WHERE source_id = $1 AND status IN ('failed', 'dead_letter')
            GROUP BY error_message, status
            ORDER BY COUNT(*) DESC
            LIMIT $2
            """,
            source_id,
            limit,
        )
        return [IndexingProblem(**dict(row)) for row in rows]


def _source_status(row: Record) -> SourceStatus:
    return SourceStatus(**dict(row))
