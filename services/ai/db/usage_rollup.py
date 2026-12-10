"""Moves raw token_usage_events into the hourly, daily and monthly usage totals in
token_usage_rollups.

Every step is safe to fail and to run again. A raw row is marked rolled up in
the same statement that adds it into the totals, so it is counted exactly once
whatever happens to the job.
"""

from datetime import datetime
from typing import Literal

from asyncpg import Connection, Pool
from asyncpg.pool import PoolConnectionProxy

from .connection import get_db_pool

Conn = Connection | PoolConnectionProxy
Grain = Literal["hour", "day", "month"]

# Held for one batch, so replicas take turns instead of racing on the same totals.
_ROLLUP_LOCK_KEY = 0x75736167655F726F  # "usage_ro"

DIMENSIONS = (
    "kind",
    "purpose",
    "user_id",
    "team_id",
    "agent_id",
    "model_id",
    "model_name",
    "provider_type",
)
COUNTERS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "request_count",
)
# Every totals row also has cost_cents, the sum over rows that had a cost, and
# unpriced_request_count, the requests whose cost was unknown.
TOTALS = (*COUNTERS, "cost_cents", "unpriced_request_count")

# A raw row's contribution to each of TOTALS.
_RAW_TOTALS = (
    *COUNTERS,
    "COALESCE(cost_cents, 0)",
    "CASE WHEN cost_cents IS NULL THEN request_count ELSE 0 END",
)

# SQL that maps a raw row's occurred_at to the start of its bucket. {tz} is the
# parameter holding the deployment time zone. Hours are always UTC hours.
_BUCKET_EXPR: dict[Grain, str] = {
    "hour": "date_trunc('hour', occurred_at, 'UTC')",
    "day": "date_trunc('day', occurred_at, {tz})",
    "month": "date_trunc('month', occurred_at, {tz})",
}


def _bucket_of(grain: Grain, tz_param: str | None) -> str:
    expr = _BUCKET_EXPR[grain]
    if "{tz}" in expr:
        if tz_param is None:
            raise ValueError(f"the {grain!r} grain needs the time zone parameter")
        return expr.format(tz=tz_param)
    return expr


def _raw_rows(grain: Grain, tz_param: str | None, source: str) -> str:
    raw = ", ".join(
        f"{expr} AS {name}" for expr, name in zip(_RAW_TOTALS, TOTALS, strict=True)
    )
    return (
        f"SELECT '{grain}' AS grain, {_bucket_of(grain, tz_param)} AS bucket, "
        f"{', '.join(DIMENSIONS)}, {raw} FROM {source}"
    )


def _roll_up_batch_sql() -> str:
    dims = ", ".join(DIMENSIONS)
    keys = f"grain, bucket, {dims}"
    per_grain = "\n            UNION ALL ".join(
        _raw_rows(grain, "$2", "batch") for grain in _BUCKET_EXPR
    )
    sums = ", ".join(f"SUM({c})" for c in TOTALS)
    additions = ",\n            ".join(f"{c} = t.{c} + EXCLUDED.{c}" for c in TOTALS)
    return f"""
    WITH batch AS (
        UPDATE token_usage_events SET rolled_up_at = NOW()
        WHERE id IN (
            SELECT id FROM token_usage_events
            WHERE rolled_up_at IS NULL
            ORDER BY id
            LIMIT $1
            FOR UPDATE SKIP LOCKED
        )
        RETURNING occurred_at, {dims}, {", ".join(COUNTERS)}, cost_cents
    ),
    upsert AS (
        INSERT INTO token_usage_rollups AS t ({keys}, {", ".join(TOTALS)})
        SELECT {keys}, {sums}
        FROM (
            {per_grain}
        ) per_grain
        GROUP BY {keys}
        ORDER BY {keys}
        ON CONFLICT ({keys}) DO UPDATE SET
            {additions}
    )
    SELECT COUNT(*) FROM batch
    """


_ROLL_UP_BATCH = _roll_up_batch_sql()


def usage_rows_sql(grain: Grain, tz_param: str | None = None) -> str:
    """SQL for every usage row at ``grain``: the totals in token_usage_rollups plus
    raw rows the rollup job hasn't added yet, bucketed the same way. Use it as a
    subquery or CTE and filter and group on its columns: ``bucket`` (when the
    hour, day or month starts), the dimensions and the totals. ``tz_param`` is
    the query parameter holding the deployment time zone, such as "$1". Hours
    are in UTC, so the hourly grain doesn't take one.

    Run it in one statement. A row being rolled up at the same moment is then
    counted on exactly one side.
    """
    columns = ", ".join(("grain", "bucket", *DIMENSIONS, *TOTALS))
    return f"""
        SELECT {columns} FROM token_usage_rollups WHERE grain = '{grain}'
        UNION ALL
        {_raw_rows(grain, tz_param, "token_usage_events")} WHERE rolled_up_at IS NULL
    """


async def roll_up_batch(conn: Conn, batch_size: int, time_zone: str) -> int | None:
    """Roll up one batch of raw rows. Returns how many rows were rolled up, or
    None if another runner holds the lock."""
    async with conn.transaction():
        if not await conn.fetchval(
            "SELECT pg_try_advisory_xact_lock($1)", _ROLLUP_LOCK_KEY
        ):
            return None
        return await conn.fetchval(_ROLL_UP_BATCH, batch_size, time_zone)


async def delete_rolled_up_events(
    conn: Conn, older_than: datetime, batch_size: int
) -> int:
    """Delete raw rows that are both rolled up and older than ``older_than``."""
    result = await conn.execute(
        """
        DELETE FROM token_usage_events WHERE id IN (
            SELECT id FROM token_usage_events
            WHERE rolled_up_at IS NOT NULL AND occurred_at < $1
            LIMIT $2
        )
        """,
        older_than,
        batch_size,
    )
    return int(result.split()[-1])


async def expire_totals(
    conn: Conn, grain: Grain, before: datetime, batch_size: int
) -> int:
    """Delete ``grain`` totals whose bucket starts before ``before``. Their
    counts already live in the coarser grains, which every raw row is added
    into as well."""
    result = await conn.execute(
        """
        DELETE FROM token_usage_rollups WHERE ctid IN (
            SELECT ctid FROM token_usage_rollups WHERE grain = $1 AND bucket < $2 LIMIT $3
        )
        """,
        grain,
        before,
        batch_size,
    )
    return int(result.split()[-1])


async def oldest_unrolled_at(conn: Conn) -> datetime | None:
    return await conn.fetchval(
        "SELECT MIN(occurred_at) FROM token_usage_events WHERE rolled_up_at IS NULL"
    )


class UsageRollupRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()
