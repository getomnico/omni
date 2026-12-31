from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import timedelta
from typing import cast

from anthropic.types import MessageParam
from asyncpg import Connection, Pool
from ulid import ULID

from config import SUBAGENT_TIMEOUT_SECONDS
from db.connection import get_db_pool
from db.messages import sanitize_jsonb_value
from subagents.models import SubagentRun, SubagentStatus

# A run can't outlive its wall-clock limit, so one still marked running well
# after that was cut off by a restart.
STALE_RUN_AFTER = timedelta(seconds=SUBAGENT_TIMEOUT_SECONDS + 60)
INTERRUPTED_ERROR = "The sub-agent was interrupted before it finished."

SUBAGENT_TRIGGER = "subagent"

# Sub-agent runs reuse the agent_runs columns for the report (summary), the
# error (error_message) and the end time (completed_at).
_COLUMNS = """
    r.id, r.chat_id, r.message_id, r.tool_call_id, r.waiting_tool_call_id,
    r.task_index, r.title,
    r.instructions, r.model_id, r.model_name, r.allowed_tools, r.status,
    r.summary, r.error_message, r.input_tokens, r.output_tokens, r.started_at,
    r.completed_at,
    COALESCE(
        (
            SELECT jsonb_agg(m.message ORDER BY m.message_seq_num)
            FROM chat_messages m
            WHERE m.chat_id = r.transcript_chat_id
        ),
        '[]'::jsonb
    ) AS transcript
"""


def _strip(value: object) -> str | None:
    if value is None:
        return None
    return cast(str, value).strip()


def _run_from_row(row: Mapping[str, object]) -> SubagentRun:
    transcript = row["transcript"]
    if isinstance(transcript, str):
        transcript = json.loads(transcript)
    if not isinstance(transcript, list):
        raise ValueError(f"transcript of agent run {row['id']} is not a list")
    allowed_tools = row["allowed_tools"]
    return SubagentRun(
        id=cast(str, _strip(row["id"])),
        chat_id=cast(str, _strip(row["chat_id"])),
        message_id=_strip(row["message_id"]),
        tool_call_id=cast(str, row["tool_call_id"]),
        waiting_tool_call_id=cast(str | None, row["waiting_tool_call_id"]),
        task_index=cast(int, row["task_index"]),
        title=cast(str, row["title"]),
        instructions=cast(str, row["instructions"]),
        model_id=_strip(row["model_id"]),
        model_name=cast(str | None, row["model_name"]),
        allowed_tools=(
            list(cast(list[str], allowed_tools)) if allowed_tools is not None else None
        ),
        status=SubagentStatus(cast(str, row["status"])),
        transcript=cast(list[MessageParam], transcript),
        report=cast(str | None, row["summary"]),
        error=cast(str | None, row["error_message"]),
        input_tokens=cast(int, row["input_tokens"]),
        output_tokens=cast(int, row["output_tokens"]),
        started_at=row["started_at"],  # type: ignore[arg-type]
        finished_at=row["completed_at"],  # type: ignore[arg-type]
    )


async def _append_messages(
    conn: Connection, run_id: str, transcript: list[MessageParam]
) -> None:
    """Write the transcript messages not yet in the run's own chat. The transcript
    only grows, so the stored rows are always a prefix of it.

    They get no content_text, which keeps them out of chat search."""
    chat_id = await conn.fetchval(
        "SELECT transcript_chat_id FROM agent_runs WHERE id = $1 FOR UPDATE", run_id
    )
    if chat_id is None:
        raise ValueError(f"agent run {run_id} has no chat for its messages")
    stored_ids = [
        cast(str, row["id"])
        for row in await conn.fetch(
            "SELECT id FROM chat_messages WHERE chat_id = $1 ORDER BY message_seq_num",
            chat_id,
        )
    ]
    new_messages = transcript[len(stored_ids) :]
    ids = stored_ids + [str(ULID()) for _ in new_messages]
    await conn.executemany(
        """
        INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message)
        VALUES ($1, $2, $3, $4, $5::jsonb)
        """,
        [
            (
                ids[index],
                chat_id,
                ids[index - 1] if index > 0 else None,
                index + 1,
                json.dumps(sanitize_jsonb_value(message)),
            )
            for index, message in enumerate(new_messages, start=len(stored_ids))
        ],
    )


class SubagentRunsRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def create(
        self,
        *,
        chat_id: str,
        tool_call_id: str,
        task_index: int,
        title: str,
        instructions: str,
        model_id: str | None,
        model_name: str | None,
        allowed_tools: list[str] | None,
    ) -> SubagentRun:
        """Insert a running sub-agent, with a chat for its messages. The assistant message that holds the
        `delegate` call is already persisted when tools run, so it is found by
        its tool call id."""
        pool = await self._get_pool()
        query = f"""
            WITH own_chat AS (
                INSERT INTO chats (id, user_id, parent_chat_id)
                SELECT $12, user_id, id FROM chats WHERE id = $2
                RETURNING id
            )
            INSERT INTO agent_runs AS r (
                id, transcript_chat_id, trigger_type, status, started_at, chat_id, message_id,
                tool_call_id, task_index, title, instructions, model_id,
                model_name, allowed_tools
            )
            VALUES (
                $1, (SELECT id FROM own_chat), $10, $11, NOW(), $2,
                (
                    SELECT m.id FROM chat_messages m
                    WHERE m.chat_id = $2
                      AND m.message->>'role' = 'assistant'
                      AND m.message->'content' @> jsonb_build_array(
                          jsonb_build_object('type', 'tool_use', 'id', $3::text)
                      )
                    ORDER BY m.message_seq_num DESC
                    LIMIT 1
                ),
                $3, $4, $5, $6, $7, $8, $9
            )
            RETURNING {_COLUMNS}
        """
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                query,
                str(ULID()),
                chat_id,
                tool_call_id,
                task_index,
                title,
                instructions,
                model_id,
                model_name,
                allowed_tools,
                SUBAGENT_TRIGGER,
                SubagentStatus.RUNNING.value,
                str(ULID()),
            )
        return _run_from_row(dict(row))

    async def save_progress(
        self,
        run_id: str,
        *,
        transcript: list[MessageParam],
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _append_messages(conn, run_id, transcript)
            await conn.execute(
                """
                UPDATE agent_runs
                SET input_tokens = $2, output_tokens = $3
                WHERE id = $1
                """,
                run_id,
                input_tokens,
                output_tokens,
            )

    async def finish(
        self,
        run_id: str,
        *,
        status: SubagentStatus,
        transcript: list[MessageParam],
        report: str | None,
        error: str | None,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _append_messages(conn, run_id, transcript)
            await conn.execute(
                """
                UPDATE agent_runs
                SET status = $2, summary = $3, error_message = $4,
                    input_tokens = $5, output_tokens = $6, completed_at = NOW()
                WHERE id = $1 AND completed_at IS NULL
                """,
                run_id,
                status.value,
                report,
                error,
                input_tokens,
                output_tokens,
            )

    async def pause(
        self,
        run_id: str,
        *,
        transcript: list[MessageParam],
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        """Save a run that stopped to wait for the user's approval or a new
        connection. Running its `delegate` call again continues it."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _append_messages(conn, run_id, transcript)
            await conn.execute(
                """
                UPDATE agent_runs
                SET status = $2, input_tokens = $3, output_tokens = $4
                WHERE id = $1 AND completed_at IS NULL
                """,
                run_id,
                SubagentStatus.WAITING_FOR_APPROVAL.value,
                input_tokens,
                output_tokens,
            )

    async def resume(self, run_id: str) -> None:
        """Mark a paused run as running again. The heartbeat restarts the
        stale-run clock, which would otherwise count from its first start."""
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_runs
                SET status = $2, heartbeat_at = NOW()
                WHERE id = $1 AND status = $3
                """,
                run_id,
                SubagentStatus.RUNNING.value,
                SubagentStatus.WAITING_FOR_APPROVAL.value,
            )

    async def list_for_call(self, chat_id: str, tool_call_id: str) -> list[SubagentRun]:
        """Runs the chat's tool call waits on: the ones a `wait`
        call paused on, or else the ones its `delegate` call started."""
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS} FROM agent_runs r
                WHERE r.chat_id = $1
                  AND COALESCE(r.waiting_tool_call_id, r.tool_call_id) = $2
                ORDER BY r.started_at, r.task_index
                """,
                chat_id,
                tool_call_id,
            )
        return [_run_from_row(dict(row)) for row in rows]

    async def set_waiting_call(self, run_ids: list[str], tool_call_id: str) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runs SET waiting_tool_call_id = $2 WHERE id = ANY($1)",
                run_ids,
                tool_call_id,
            )

    async def waiting_calls(self, chat_id: str) -> set[str]:
        """Tool calls in the chat with a sub-agent waiting for the user."""
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT DISTINCT COALESCE(waiting_tool_call_id, tool_call_id)
                    AS tool_call_id
                FROM agent_runs
                WHERE chat_id = $1 AND status = $2
                """,
                chat_id,
                SubagentStatus.WAITING_FOR_APPROVAL.value,
            )
        return {cast(str, row["tool_call_id"]) for row in rows}

    async def list_for_chat(self, chat_id: str) -> list[SubagentRun]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_runs
                SET status = $2, error_message = $3, completed_at = NOW()
                WHERE chat_id = $1 AND status = $4
                  AND COALESCE(heartbeat_at, started_at) < NOW() - $5::interval
                """,
                chat_id,
                SubagentStatus.FAILED.value,
                INTERRUPTED_ERROR,
                SubagentStatus.RUNNING.value,
                STALE_RUN_AFTER,
            )
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS} FROM agent_runs r
                WHERE r.chat_id = $1
                ORDER BY r.started_at, r.task_index
                """,
                chat_id,
            )
        return [_run_from_row(dict(row)) for row in rows]

    async def count_delegate_calls_since_last_user_message(self, chat_id: str) -> int:
        """`delegate` calls made since the user last wrote in this chat.

        Tool results are stored as user-role messages too, so only messages
        with at least one non-tool-result block count as the user writing.
        """
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            count = await conn.fetchval(
                """
                SELECT COUNT(DISTINCT r.tool_call_id)
                FROM agent_runs r
                WHERE r.chat_id = $1
                  AND r.started_at >= COALESCE((
                      SELECT MAX(m.created_at) FROM chat_messages m
                      WHERE m.chat_id = $1
                        AND m.message->>'role' = 'user'
                        AND CASE
                            WHEN jsonb_typeof(m.message->'content') = 'array' THEN EXISTS (
                                SELECT 1
                                FROM jsonb_array_elements(m.message->'content') AS block
                                WHERE block->>'type' <> 'tool_result'
                            )
                            ELSE TRUE
                        END
                  ), '-infinity'::timestamptz)
                """,
                chat_id,
            )
        return cast(int, count)
