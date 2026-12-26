from datetime import datetime
from typing import Optional
from ulid import ULID
from asyncpg import Pool

from .models import Chat, ChatListItem
from .connection import get_db_pool

_CHAT_COLUMNS = (
    "id, user_id, title, model_id, agent_id, project_id, created_at, updated_at"
)

# In chats.memory_snapshot while a turn is rendering the block, followed by an id.
_SNAPSHOT_CLAIM = "rendering:"

# Messages don't touch chats.updated_at, so a chat's last activity is its newest message.
_CHAT_ACTIVITY_SQL = """GREATEST(
    c.updated_at,
    (SELECT MAX(lm.created_at) FROM chat_messages lm WHERE lm.chat_id = c.id)
)"""


class ChatsRepository:
    def __init__(self, pool: Optional[Pool] = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        """Get database pool"""
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def create(
        self,
        user_id: str,
        title: Optional[str] = None,
        model_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> Chat:
        """Create a new chat"""
        pool = await self._get_pool()

        chat_id = str(ULID())

        query = f"""
            INSERT INTO chats (id, user_id, title, model_id, agent_id, project_id, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, NOW(), NOW())
            RETURNING {_CHAT_COLUMNS}
        """

        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                query, chat_id, user_id, title, model_id, agent_id, project_id
            )

        return Chat.from_row(dict(row))

    async def get(self, chat_id: str) -> Optional[Chat]:
        """Get a chat by ID"""
        pool = await self._get_pool()

        query = f"""
            SELECT {_CHAT_COLUMNS}
            FROM chats
            WHERE id = $1 AND is_deleted = FALSE
        """

        async with pool.acquire() as conn:
            row = await conn.fetchrow(query, chat_id)

        if row:
            return Chat.from_row(dict(row))
        return None

    async def list_recent(
        self,
        user_id: str,
        limit: int,
        since: datetime | None = None,
        until: datetime | None = None,
        project_id: str | None = None,
        exclude_chat_id: str | None = None,
    ) -> list[ChatListItem]:
        """A user's non-empty, non-deleted chats by last activity, newest first.

        since (inclusive) and until (exclusive) bound the chat's last activity.
        """
        pool = await self._get_pool()

        query = f"""
            SELECT *
            FROM (
                SELECT
                    c.id,
                    c.title,
                    c.project_id,
                    p.name AS project_name,
                    {_CHAT_ACTIVITY_SQL} AS last_activity_at,
                    (
                        SELECT COUNT(*)::integer
                        FROM chat_messages count_cm
                        WHERE count_cm.chat_id = c.id
                    ) AS message_count
                FROM chats c
                LEFT JOIN projects p ON p.id = c.project_id
                WHERE c.user_id = $1
                  AND c.is_deleted = FALSE
                  AND ($2::varchar IS NULL OR c.id <> $2::varchar)
                  AND ($3::char(26) IS NULL OR c.project_id = $3::char(26))
            ) activity
            WHERE message_count > 0
              AND ($4::timestamptz IS NULL OR last_activity_at >= $4::timestamptz)
              AND ($5::timestamptz IS NULL OR last_activity_at < $5::timestamptz)
            ORDER BY last_activity_at DESC, id DESC
            LIMIT $6
        """

        async with pool.acquire() as conn:
            rows = await conn.fetch(
                query, user_id, exclude_chat_id, project_id, since, until, limit
            )

        return [ChatListItem.from_row(dict(row)) for row in rows]

    async def set_routed_model(self, chat_id: str, model_id: str) -> bool:
        """Give a chat created without a model its model. False if it has one.

        The condition makes the first writer win, so a reconnect or a second
        stream request that routed at the same time can't change the model.
        """
        pool = await self._get_pool()
        query = """
            UPDATE chats SET model_id = $2
            WHERE id = $1 AND model_id IS NULL
        """
        async with pool.acquire() as conn:
            status = await conn.execute(query, chat_id, model_id)
        return status == "UPDATE 1"

    async def get_memory_snapshot(self, chat_id: str) -> str | None:
        """The chat's stored memory block, or None if it has to be rendered."""
        pool = await self._get_pool()
        snapshot = await pool.fetchval(
            "SELECT memory_snapshot FROM chats WHERE id = $1", chat_id
        )
        if snapshot is None or snapshot.startswith(_SNAPSHOT_CLAIM):
            return None
        return snapshot

    async def claim_memory_snapshot(
        self, chat_id: str, project_id: str | None
    ) -> str | None:
        """Mark the block as being rendered, before the memory it shows is read.

        Clearing snapshots or moving the chat to another project removes the mark.
        Without it, a block rendered just before an entry is deleted could be stored
        just after, and the chat would show the deleted entry from then on.

        None if the chat has a block by now, or is no longer in that project.
        """
        pool = await self._get_pool()
        return await pool.fetchval(
            """
            UPDATE chats SET memory_snapshot = $3
            WHERE id = $1 AND project_id IS NOT DISTINCT FROM $2
              AND (memory_snapshot IS NULL OR starts_with(memory_snapshot, $4))
            RETURNING memory_snapshot
            """,
            chat_id,
            project_id,
            f"{_SNAPSHOT_CLAIM}{ULID()}",
            _SNAPSHOT_CLAIM,
        )

    async def store_memory_snapshot(self, chat_id: str, claim: str, block: str) -> bool:
        """Store a rendered block. False if its claim is gone, so it may be out of date."""
        pool = await self._get_pool()
        status = await pool.execute(
            "UPDATE chats SET memory_snapshot = $3 WHERE id = $1 AND memory_snapshot = $2",
            chat_id,
            claim,
            block,
        )
        return status == "UPDATE 1"

    async def clear_memory_snapshots(self, user_id: str) -> None:
        pool = await self._get_pool()
        await pool.execute(
            """
            UPDATE chats SET memory_snapshot = NULL
            WHERE user_id = $1 AND memory_snapshot IS NOT NULL
            """,
            user_id,
        )

    async def update_title(self, chat_id: str, title: str) -> Optional[Chat]:
        """Update the title of a chat"""
        pool = await self._get_pool()

        query = f"""
            UPDATE chats
            SET title = $2, updated_at = NOW()
            WHERE id = $1 AND is_deleted = FALSE
            RETURNING {_CHAT_COLUMNS}
        """

        async with pool.acquire() as conn:
            row = await conn.fetchrow(query, chat_id, title)

        if row:
            return Chat.from_row(dict(row))
        return None
