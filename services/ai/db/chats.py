from datetime import datetime
from typing import Optional
from ulid import ULID
from asyncpg import Pool

from .models import Chat, ChatListItem, ChatSearchHit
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

    async def search(
        self,
        user_id: str,
        query: str,
        limit: int,
        exclude_chat_id: str | None = None,
        project_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[ChatSearchHit]:
        """Search a user's non-deleted chats by title or message content.

        When project_id is given, results are scoped to that project's chats;
        the project must still belong to user_id (enforced by the user_id match).
        since (inclusive) and until (exclusive) bound the chat's last activity.
        """
        pool = await self._get_pool()

        search_query = f"""
            WITH title_matches AS (
                SELECT
                    c.id,
                    c.title,
                    {_CHAT_ACTIVITY_SQL} AS updated_at,
                    NULL::varchar AS matched_message_id,
                    NULL::text AS snippet,
                    (
                        SELECT COUNT(*)::integer
                        FROM chat_messages count_cm
                        WHERE count_cm.chat_id = c.id
                    ) AS message_count,
                    pdb.score(c.id) AS score,
                    'title'::text AS source
                FROM chats c
                WHERE c.title IS NOT NULL
                  AND c.title ||| $2
                  AND c.user_id = $1
                  AND c.is_deleted = FALSE
                  AND ($3::varchar IS NULL OR c.id <> $3::varchar)
                  AND ($5::char(26) IS NULL OR c.project_id = $5::char(26))
                  AND ($6::timestamptz IS NULL OR {_CHAT_ACTIVITY_SQL} >= $6::timestamptz)
                  AND ($7::timestamptz IS NULL OR {_CHAT_ACTIVITY_SQL} < $7::timestamptz)
            ),
            message_matches AS (
                SELECT DISTINCT ON (c.id)
                    c.id,
                    c.title,
                    {_CHAT_ACTIVITY_SQL} AS updated_at,
                    cm.id AS matched_message_id,
                    cm.content_text AS snippet,
                    (
                        SELECT COUNT(*)::integer
                        FROM chat_messages count_cm
                        WHERE count_cm.chat_id = c.id
                    ) AS message_count,
                    pdb.score(cm.id) AS score,
                    'message'::text AS source
                FROM chat_messages cm
                JOIN chats c ON c.id = cm.chat_id
                WHERE cm.content_text IS NOT NULL
                  AND cm.content_text ||| $2
                  AND c.user_id = $1
                  AND c.is_deleted = FALSE
                  AND ($3::varchar IS NULL OR c.id <> $3::varchar)
                  AND ($5::char(26) IS NULL OR c.project_id = $5::char(26))
                  AND ($6::timestamptz IS NULL OR {_CHAT_ACTIVITY_SQL} >= $6::timestamptz)
                  AND ($7::timestamptz IS NULL OR {_CHAT_ACTIVITY_SQL} < $7::timestamptz)
                ORDER BY c.id, score DESC, cm.id
            ),
            ranked_matches AS (
                SELECT DISTINCT ON (id)
                    id,
                    title,
                    updated_at,
                    matched_message_id,
                    snippet,
                    message_count,
                    score,
                    source
                FROM (
                    SELECT * FROM title_matches
                    UNION ALL
                    SELECT * FROM message_matches
                ) AS all_matches
                ORDER BY id, score DESC
            )
            SELECT
                ranked.id,
                ranked.title,
                ranked.updated_at,
                COALESCE(ranked.matched_message_id, message.matched_message_id)
                    AS matched_message_id,
                left(
                    CASE
                        WHEN message.matched_message_id IS NOT NULL
                            THEN message.snippet
                        ELSE COALESCE(preview.preview_snippet, ranked.snippet)
                    END,
                    500
                ) AS snippet,
                ranked.message_count,
                CASE
                    WHEN message.matched_message_id IS NOT NULL THEN 'message'
                    ELSE ranked.source
                END AS source
            FROM ranked_matches ranked
            LEFT JOIN message_matches message ON message.id = ranked.id
            LEFT JOIN LATERAL (
                SELECT cm.content_text AS preview_snippet
                FROM chat_messages cm
                WHERE ranked.source = 'title'
                  AND cm.chat_id = ranked.id
                  AND cm.content_text IS NOT NULL
                  AND btrim(cm.content_text) <> ''
                ORDER BY cm.message_seq_num ASC
                LIMIT 1
            ) preview ON TRUE
            ORDER BY ranked.score DESC, ranked.updated_at DESC, ranked.id
            LIMIT $4
        """

        async with pool.acquire() as conn:
            rows = await conn.fetch(
                search_query,
                user_id,
                query,
                exclude_chat_id,
                limit,
                project_id,
                since,
                until,
            )

        return [ChatSearchHit.from_row(dict(row)) for row in rows]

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
