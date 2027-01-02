import json
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Optional

from asyncpg import Pool
from ulid import ULID

from .connection import get_db_pool


class ToolApprovalType(str, Enum):
    APPROVAL = "approval"
    OAUTH = "oauth"


class ToolApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    COMPLETED = "completed"
    EXPIRED = "expired"


class ApprovalSource(str, Enum):
    """Who approved a call."""

    PERSON = "person"
    MODEL_CHECK = "model_check"
    ALWAYS_ALLOWED = "always_allowed"


@dataclass(frozen=True)
class ToolApproval:
    id: str
    chat_id: str
    user_id: str
    tool_name: str
    tool_input: dict[str, Any]
    status: ToolApprovalStatus
    created_at: datetime | None
    resolved_at: datetime | None
    resolved_by: str | None
    approval_type: ToolApprovalType
    tool_call_id: str | None
    source_id: str | None
    source_type: str | None
    provider: str | None
    oauth_start_url: str | None
    # Set when a sub-agent asked for this. The sub-agent's own tool call is
    # `tool_call_id`; the chat waits on its sub-agent `wait` call, or on
    # the `delegate` call that started the sub-agent.
    agent_run_id: str | None = None
    delegate_tool_call_id: str | None = None
    subagent_title: str | None = None
    # The user's reply to an `ask_user_question` call.
    answer: dict[str, Any] | None = None
    # The source's action the call runs. None when only a person may approve it.
    action_name: str | None = None
    approval_source: ApprovalSource | None = None
    # Why the call ran without asking, or why the user was asked.
    review_reason: str | None = None

    @property
    def chat_tool_call_id(self) -> str | None:
        """The tool call in the chat's own conversation that waits on this."""
        if self.agent_run_id is not None:
            return self.delegate_tool_call_id
        return self.tool_call_id

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "ToolApproval":
        return cls(
            id=row["id"],
            chat_id=row["chat_id"],
            user_id=row["user_id"],
            tool_name=row["tool_name"],
            tool_input=_jsonb_value(row["tool_input"]),
            status=ToolApprovalStatus(row["status"]),
            created_at=row.get("created_at"),
            resolved_at=row.get("resolved_at"),
            resolved_by=row.get("resolved_by"),
            approval_type=ToolApprovalType(row["approval_type"]),
            tool_call_id=row.get("tool_call_id"),
            source_id=row.get("source_id"),
            source_type=row.get("source_type"),
            provider=row.get("provider"),
            oauth_start_url=row.get("oauth_start_url"),
            agent_run_id=_strip(row.get("agent_run_id")),
            delegate_tool_call_id=row.get("delegate_tool_call_id"),
            subagent_title=row.get("subagent_title"),
            answer=_jsonb_object_or_none(row.get("answer")),
            action_name=row.get("action_name"),
            approval_source=(
                ApprovalSource(row["approval_source"])
                if row.get("approval_source") is not None
                else None
            ),
            review_reason=row.get("review_reason"),
        )


def _strip(value: str | None) -> str | None:
    return value.strip() if value is not None else None


def _jsonb_value(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        decoded = json.loads(value)
    else:
        decoded = value
    if not isinstance(decoded, dict):
        raise ValueError("tool_input must be a JSON object")
    return decoded


def _jsonb_object_or_none(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    return _jsonb_value(value)


_COLUMNS = """
    a.id, a.chat_id, a.user_id, a.tool_name, a.tool_input, a.status,
    a.created_at, a.resolved_at, a.resolved_by, a.approval_type,
    a.tool_call_id, a.source_id, a.source_type, a.provider, a.oauth_start_url,
    a.agent_run_id, a.answer, a.action_name, a.approval_source, a.review_reason,
    COALESCE(r.waiting_tool_call_id, r.tool_call_id) AS delegate_tool_call_id,
    r.title AS subagent_title
"""


class ToolApprovalsRepository:
    def __init__(self, pool: Optional[Pool] = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def create_pending(
        self,
        *,
        chat_id: str,
        user_id: str,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_call_id: str,
        approval_type: ToolApprovalType = ToolApprovalType.APPROVAL,
        source_id: str | None = None,
        source_type: str | None = None,
        provider: str | None = None,
        oauth_start_url: str | None = None,
        agent_run_id: str | None = None,
        action_name: str | None = None,
        review_reason: str | None = None,
    ) -> ToolApproval:
        return await self._create(
            chat_id=chat_id,
            user_id=user_id,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_call_id=tool_call_id,
            approval_type=approval_type,
            source_id=source_id,
            source_type=source_type,
            provider=provider,
            oauth_start_url=oauth_start_url,
            agent_run_id=agent_run_id,
            action_name=action_name,
            review_reason=review_reason,
            status=ToolApprovalStatus.PENDING,
            approval_source=None,
        )

    async def create_automatic(
        self,
        *,
        chat_id: str,
        user_id: str,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_call_id: str,
        source_id: str | None,
        source_type: str | None,
        action_name: str | None,
        agent_run_id: str | None,
        approval_source: ApprovalSource,
        review_reason: str | None,
    ) -> ToolApproval:
        """Record a call that runs without asking.

        It is stored as completed, not approved, because an approved call that
        was interrupted runs again when the chat is opened. A call nobody
        clicked on must not do that.
        """
        return await self._create(
            chat_id=chat_id,
            user_id=user_id,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_call_id=tool_call_id,
            approval_type=ToolApprovalType.APPROVAL,
            source_id=source_id,
            source_type=source_type,
            provider=None,
            oauth_start_url=None,
            agent_run_id=agent_run_id,
            action_name=action_name,
            review_reason=review_reason,
            status=ToolApprovalStatus.COMPLETED,
            approval_source=approval_source,
        )

    async def _create(
        self,
        *,
        chat_id: str,
        user_id: str,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_call_id: str,
        approval_type: ToolApprovalType,
        source_id: str | None,
        source_type: str | None,
        provider: str | None,
        oauth_start_url: str | None,
        agent_run_id: str | None,
        action_name: str | None,
        review_reason: str | None,
        status: ToolApprovalStatus,
        approval_source: ApprovalSource | None,
    ) -> ToolApproval:
        approval_id = str(ULID())
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                WITH a AS (
                INSERT INTO tool_approvals (
                    id,
                    chat_id,
                    user_id,
                    tool_name,
                    tool_input,
                    approval_type,
                    tool_call_id,
                    source_id,
                    source_type,
                    provider,
                    oauth_start_url,
                    agent_run_id,
                    action_name,
                    review_reason,
                    status,
                    approval_source,
                    resolved_at
                )
                VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12,
                    $13, $14, $15::text, $16,
                    CASE WHEN $15::text = 'pending' THEN NULL ELSE NOW() END
                )
                RETURNING *
                )
                SELECT {_COLUMNS}
                FROM a LEFT JOIN agent_runs r ON r.id = a.agent_run_id
                """,
                approval_id,
                chat_id,
                user_id,
                tool_name,
                json.dumps(tool_input),
                approval_type.value,
                tool_call_id,
                source_id,
                source_type,
                provider,
                oauth_start_url,
                agent_run_id,
                action_name,
                review_reason,
                status.value,
                approval_source.value if approval_source is not None else None,
            )

        return ToolApproval.from_row(dict(row))

    async def update_status(
        self,
        approval_id: str,
        status: ToolApprovalStatus,
        resolved_by: str | None = None,
    ) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE tool_approvals
                SET status = $2,
                    resolved_at = CASE WHEN $2 = 'pending' THEN NULL ELSE NOW() END,
                    resolved_by = CASE
                        WHEN $2 = 'pending' THEN NULL
                        ELSE COALESCE($3, resolved_by)
                    END
                WHERE id = $1
                """,
                approval_id,
                status.value,
                resolved_by,
            )

    async def list_for_chat(
        self,
        *,
        chat_id: str,
        approval_type: ToolApprovalType | None = None,
        statuses: set[ToolApprovalStatus],
        active_tool_call_ids: set[str] | None = None,
    ) -> list[ToolApproval]:
        if active_tool_call_ids is not None and not active_tool_call_ids:
            return []

        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS}
                FROM tool_approvals a
                LEFT JOIN agent_runs r ON r.id = a.agent_run_id
                WHERE a.chat_id = $1
                  AND ($2::text IS NULL OR a.approval_type = $2)
                  AND a.status = ANY($3::text[])
                  AND (
                      $4::text[] IS NULL
                      OR CASE
                          WHEN a.agent_run_id IS NULL THEN a.tool_call_id = ANY($4::text[])
                          ELSE COALESCE(r.waiting_tool_call_id, r.tool_call_id)
                              = ANY($4::text[])
                      END
                  )
                ORDER BY a.created_at ASC
                """,
                chat_id,
                approval_type.value if approval_type is not None else None,
                [status.value for status in statuses],
                (
                    list(active_tool_call_ids)
                    if active_tool_call_ids is not None
                    else None
                ),
            )

        return [ToolApproval.from_row(dict(row)) for row in rows]

    async def ran_without_asking(self, chat_id: str) -> bool:
        """Whether a call of the chat or its sub-agents was approved automatically."""
        pool = await self._get_pool()
        return await pool.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM tool_approvals
                WHERE chat_id = $1 AND approval_source = ANY($2::text[])
            )
            """,
            chat_id,
            [
                ApprovalSource.MODEL_CHECK.value,
                ApprovalSource.ALWAYS_ALLOWED.value,
            ],
        )

    async def list_for_run(
        self, agent_run_id: str, statuses: set[ToolApprovalStatus]
    ) -> list[ToolApproval]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS}
                FROM tool_approvals a
                JOIN agent_runs r ON r.id = a.agent_run_id
                WHERE a.agent_run_id = $1 AND a.status = ANY($2::text[])
                ORDER BY a.created_at ASC
                """,
                agent_run_id,
                [status.value for status in statuses],
            )
        return [ToolApproval.from_row(dict(row)) for row in rows]
