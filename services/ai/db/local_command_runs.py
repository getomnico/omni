from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

from asyncpg import Pool
from ulid import ULID

from .connection import get_db_pool


class CommandDecisionKind(str, Enum):
    APPROVED = "approved"
    DECLINED = "declined"
    ALLOWED_BY_PREFIX = "allowed_by_prefix"


@dataclass(frozen=True)
class LocalCommandRun:
    """A command the desktop app decided about, as the app reported it. omni-ai owns the table."""

    chat_id: str
    user_id: str
    # Null once the device is deleted.
    device_id: str | None
    tool_call_id: str | None
    root_label: str
    command: str
    decision: CommandDecisionKind
    prefix: str | None
    decided_at: datetime
    exit_code: int | None


class LocalCommandRunsRepository:
    def __init__(self, pool: Optional[Pool] = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def record(self, run: LocalCommandRun) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO local_command_runs (
                    id, chat_id, user_id, device_id, tool_call_id, root_label,
                    command, decision, prefix, decided_at, exit_code
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                """,
                str(ULID()),
                run.chat_id,
                run.user_id,
                run.device_id,
                run.tool_call_id,
                run.root_label,
                run.command,
                run.decision.value,
                run.prefix,
                run.decided_at,
                run.exit_code,
            )

    async def list_for_chat(self, chat_id: str) -> list[LocalCommandRun]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT chat_id, user_id, device_id, tool_call_id, root_label, command,
                       decision, prefix, decided_at, exit_code
                FROM local_command_runs
                WHERE chat_id = $1
                ORDER BY created_at
                """,
                chat_id,
            )
        return [
            LocalCommandRun(
                chat_id=row["chat_id"].strip(),
                user_id=row["user_id"].strip(),
                device_id=(
                    row["device_id"].strip() if row["device_id"] is not None else None
                ),
                tool_call_id=row["tool_call_id"],
                root_label=row["root_label"],
                command=row["command"],
                decision=CommandDecisionKind(row["decision"]),
                prefix=row["prefix"],
                decided_at=row["decided_at"],
                exit_code=row["exit_code"],
            )
            for row in rows
        ]
