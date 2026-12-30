from typing import Dict, Any, Optional, List
from datetime import datetime
from ulid import ULID
import asyncpg
from asyncpg import Pool
import json

from .models import ChatMessage, ChatMessageError
from .connection import get_db_pool


def _sanitize_jsonb_value(value: Any) -> Any:
    # Postgres JSONB rejects NUL bytes, but tool/sandbox output can contain them.
    # Preserve the payload shape while escaping NULs before JSON serialization.
    if isinstance(value, str):
        return value.replace("\x00", "\\x00")
    if isinstance(value, list):
        return [_sanitize_jsonb_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _sanitize_jsonb_value(item) for key, item in value.items()}
    return value


def _extract_content_text(message: Dict[str, Any]) -> Optional[str]:
    """Plain-text projection of a message for search/title. Mirrors omni-web's
    extractContentText so rows written here match those written by the web."""
    if message.get("role") not in ("user", "assistant"):
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        joined = "\n".join(p for p in parts if p)
        return joined or None
    return None


def owner_replied(messages: List[ChatMessage]) -> bool:
    """Whether the owner of a scheduled run's chat has written in it.

    The first message is the task's instructions, and tool results have no text.
    """
    return any(
        message.message["role"] == "user" and _extract_content_text(message.message)
        for message in messages[1:]
    )


class MessagesRepository:
    def __init__(self, pool: Optional[Pool] = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        """Get database pool"""
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def update_message_content(
        self, message_id: str, message: Dict[str, Any]
    ) -> None:
        """Replace only the JSONB `message` payload for a chat_messages row.

        Intentionally does not touch `content_text`: that column carries a BM25
        index, so it should be written once when a streamed message is finalized,
        not on every intermediate content update. Use `update_content_text` for
        the finalization write.
        """
        pool = await self._get_pool()
        message = _sanitize_jsonb_value(message)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE chat_messages SET message = $1 WHERE id = $2",
                json.dumps(message),
                message_id,
            )

    async def update_content_text(
        self, message_id: str, message: Dict[str, Any]
    ) -> None:
        """Derive and persist the BM25-indexed `content_text` for a message.

        Call once when a streamed message is finalized (all content received),
        not on intermediate updates, to avoid repeated BM25 index writes.
        """
        pool = await self._get_pool()
        content_text = _extract_content_text(message)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE chat_messages SET content_text = $1 WHERE id = $2",
                content_text,
                message_id,
            )

    async def update_error(
        self, message_id: str, error: Optional[ChatMessageError] = None
    ) -> ChatMessage:
        """Set the `error` column for a chat_messages row.

        Used to mark an assistant turn as failed when no partial content was
        produced (so the row carries the error without a content update).
        """
        pool = await self._get_pool()
        serialized = _sanitize_jsonb_value(error)
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE chat_messages SET error = $1 WHERE id = $2
                RETURNING id, chat_id, message_seq_num, message, parent_id,
                          content_text, error, created_at
                """,
                json.dumps(serialized) if serialized is not None else None,
                message_id,
            )
        if row is None:
            raise ValueError(f"Message {message_id} does not exist")
        return ChatMessage.from_row(dict(row))

    async def finalize_error(
        self,
        message_id: str,
        message: Dict[str, Any],
        error: ChatMessageError,
    ) -> ChatMessage:
        """Finalize an assistant row as a failed turn in one atomic UPDATE.

        Writes `message` (partial content), the derived BM25 `content_text`,
        and `error` together so an interrupted stream can never leave partial
        content without its error (or vice versa).
        """
        pool = await self._get_pool()
        message = _sanitize_jsonb_value(message)
        content_text = _extract_content_text(message)
        serialized_error = _sanitize_jsonb_value(error)
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE chat_messages
                SET message = $1, content_text = $2, error = $3
                WHERE id = $4
                RETURNING id, chat_id, message_seq_num, message, parent_id,
                          content_text, error, created_at
                """,
                json.dumps(message),
                content_text,
                json.dumps(serialized_error),
                message_id,
            )
        if row is None:
            raise ValueError(f"Message {message_id} does not exist")
        return ChatMessage.from_row(dict(row))

    async def create(
        self,
        chat_id: str,
        message: Dict[str, Any],
        parent_id: Optional[str] = None,
        error: Optional[ChatMessageError] = None,
        message_id: Optional[str] = None,
    ) -> ChatMessage:
        """Create a new message in a chat"""
        pool = await self._get_pool()

        message_id = message_id or str(ULID())

        # Get the next sequence number for this chat
        seq_query = """
            SELECT COALESCE(MAX(message_seq_num), 0) + 1 as next_seq
            FROM chat_messages
            WHERE chat_id = $1
        """

        message = _sanitize_jsonb_value(message)
        content_text = _extract_content_text(message)
        serialized_error = _sanitize_jsonb_value(error)

        async with pool.acquire() as conn:
            next_seq = await conn.fetchval(seq_query, chat_id)

            query = """
                INSERT INTO chat_messages (id, chat_id, message_seq_num, message, parent_id, content_text, error, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
                ON CONFLICT (id) DO NOTHING
                RETURNING id, chat_id, message_seq_num, message, parent_id, content_text, error, created_at
            """

            row = await conn.fetchrow(
                query,
                message_id,
                chat_id,
                next_seq,
                json.dumps(message),
                parent_id,
                content_text,
                json.dumps(serialized_error) if serialized_error is not None else None,
            )
            if row is None:
                row = await conn.fetchrow(
                    """
                    SELECT id, chat_id, message_seq_num, message, parent_id,
                           content_text, error, created_at
                    FROM chat_messages
                    WHERE id = $1 AND chat_id = $2
                    """,
                    message_id,
                    chat_id,
                )
                if row is None:
                    raise ValueError("Message id is already used by another chat")

        return ChatMessage.from_row(dict(row))

    async def delete(self, message_id: str) -> None:
        """Delete a chat_messages row.

        Used to clean up an early-persisted assistant row when the stream ends
        before any content is committed, so an empty assistant message never
        poisons the conversation history.
        """
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM chat_messages WHERE id = $1", message_id)

    async def get_by_chat(self, chat_id: str) -> List[ChatMessage]:
        """Get all messages for a chat"""
        pool = await self._get_pool()

        query = """
            SELECT id, chat_id, message_seq_num, message, parent_id, error, created_at
            FROM chat_messages
            WHERE chat_id = $1
            ORDER BY message_seq_num
        """

        async with pool.acquire() as conn:
            rows = await conn.fetch(query, chat_id)

        return [ChatMessage.from_row(dict(row)) for row in rows]

    async def get_by_id_in_chat(
        self, chat_id: str, message_id: str
    ) -> ChatMessage | None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, chat_id, message_seq_num, message, parent_id,
                       content_text, error, created_at
                FROM chat_messages
                WHERE chat_id = $1 AND id = $2
                """,
                chat_id,
                message_id,
            )
        return ChatMessage.from_row(dict(row)) if row is not None else None

    async def get_active_path(
        self, chat_id: str, message_id: Optional[str] = None
    ) -> List[ChatMessage]:
        """Get a root-to-leaf path, optionally anchored at a specific message.

        Without ``message_id``, this preserves the existing behavior and finds
        the leaf with the highest sequence number. When an anchor is supplied,
        the highest-sequence descendant leaf under that message is selected, so
        callers receive the full branch after a matching message.
        """
        pool = await self._get_pool()

        query = """
            WITH RECURSIVE
            descendants AS (
                SELECT cm.*
                FROM chat_messages cm
                WHERE cm.chat_id = $1
                  AND $2::varchar IS NOT NULL
                  AND cm.id = $2::varchar

                UNION ALL

                SELECT child.*
                FROM chat_messages child
                JOIN descendants parent ON child.parent_id = parent.id
                WHERE child.chat_id = $1
            ),
            anchored_leaf AS (
                SELECT descendant.*
                FROM descendants descendant
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM chat_messages child
                    WHERE child.chat_id = $1
                      AND child.parent_id = descendant.id
                )
                ORDER BY descendant.message_seq_num DESC
                LIMIT 1
            ),
            active_leaf AS (
                SELECT cm.*
                FROM chat_messages cm
                WHERE cm.chat_id = $1
                  AND $2::varchar IS NULL
                  AND cm.id NOT IN (
                      SELECT DISTINCT parent_id
                      FROM chat_messages
                      WHERE chat_id = $1 AND parent_id IS NOT NULL
                  )
                ORDER BY cm.message_seq_num DESC
                LIMIT 1
            ),
            seed AS (
                SELECT * FROM anchored_leaf
                UNION ALL
                SELECT * FROM active_leaf
            ),
            walk_up AS (
                SELECT seed.id, seed.chat_id, seed.message_seq_num, seed.message,
                       seed.parent_id, seed.error, seed.created_at
                FROM seed

                UNION ALL

                SELECT parent.id, parent.chat_id, parent.message_seq_num, parent.message,
                       parent.parent_id, parent.error, parent.created_at
                FROM chat_messages parent
                JOIN walk_up child ON parent.id = child.parent_id
                WHERE parent.chat_id = $1
            )
            SELECT * FROM walk_up ORDER BY message_seq_num
        """

        async with pool.acquire() as conn:
            rows = await conn.fetch(query, chat_id, message_id)

        return [ChatMessage.from_row(dict(row)) for row in rows]
