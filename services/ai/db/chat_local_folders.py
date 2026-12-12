from dataclasses import dataclass
from typing import Optional

from asyncpg import Pool

from .connection import get_db_pool


@dataclass(frozen=True)
class ChatLocalFolder:
    """A folder on the user's desktop device that a chat works in. omni-web owns the table."""

    chat_id: str
    device_id: str
    root_id: str
    root_label: str
    # The approval where the user allowed edits for the rest of the chat.
    edits_approval_id: str | None

    @classmethod
    def from_row(cls, row: dict) -> "ChatLocalFolder":
        return cls(
            chat_id=row["chat_id"].strip(),
            device_id=row["device_id"].strip(),
            root_id=row["root_id"],
            root_label=row["root_label"],
            edits_approval_id=row["edits_approval_id"],
        )


class ChatLocalFoldersRepository:
    def __init__(self, pool: Optional[Pool] = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def get(self, chat_id: str) -> ChatLocalFolder | None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT f.chat_id, f.device_id, f.root_id, f.root_label, f.edits_approval_id
                FROM chat_local_folders f
                JOIN devices d ON d.id = f.device_id
                WHERE f.chat_id = $1 AND d.revoked_at IS NULL
                """,
                chat_id,
            )
        return ChatLocalFolder.from_row(dict(row)) if row else None
