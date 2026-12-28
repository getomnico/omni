"""Storage for `chat_memory_reviews`: chats the background memory review still has to read.

Any number of replicas may claim. A claim is a lease with a fencing token, so a
review interrupted by a restart is claimed again once its lease runs out, and a
worker that lost its lease can't finish the review of the one that took over.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from asyncpg import Pool
from ulid import ULID

from .connection import get_db_pool

MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class ReviewClaim:
    chat_id: str
    user_id: str
    # The review reads messages with a higher message_seq_num than this.
    reviewed_seq: int
    due_at: datetime
    forgotten: list[str]
    attempts: int
    claim_token: str


class MemoryReviewsRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def add(
        self,
        user_id: str,
        chat_id: str,
        project_id: str | None,
        reviewed_seq: int,
        quiet: timedelta,
    ) -> None:
        """Make sure the chat has a review waiting. One that already is keeps its start.

        Does nothing if the chat is no longer in that project: the messages were written
        in the project it left. The lock waits for a move that is under way.
        """
        pool = await self._get_pool()
        await pool.execute(
            """
            INSERT INTO chat_memory_reviews (chat_id, user_id, reviewed_seq, due_at)
            SELECT id, $2, $3, NOW() + $4 FROM chats
            WHERE id = $1 AND project_id IS NOT DISTINCT FROM $5
            FOR SHARE
            ON CONFLICT (chat_id) DO NOTHING
            """,
            chat_id,
            user_id,
            reviewed_seq,
            quiet,
            project_id,
        )

    async def postpone(self, chat_id: str, quiet: timedelta, max_messages: int) -> None:
        """Restart the quiet period, or end it once `max_messages` user messages wait.

        `due_at` always moves forward, which is how `finish` can tell that the chat
        went on while its review ran.
        """
        pool = await self._get_pool()
        await pool.execute(
            """
            UPDATE chat_memory_reviews r
            SET attempts = 0,
                due_at = CASE WHEN (
                    SELECT COUNT(*) FROM chat_messages m
                    WHERE m.chat_id = r.chat_id AND m.message_seq_num > r.reviewed_seq
                      AND m.message->>'role' = 'user' AND m.content_text IS NOT NULL
                ) >= $3 THEN NOW() ELSE NOW() + $2 END
            WHERE r.chat_id = $1
            """,
            chat_id,
            quiet,
            max_messages,
        )

    async def drop(self, chat_id: str) -> None:
        pool = await self._get_pool()
        await pool.execute(
            "DELETE FROM chat_memory_reviews WHERE chat_id = $1", chat_id
        )

    async def claim(self, lease: timedelta) -> ReviewClaim | None:
        """The review that has been due longest, or None.

        Skips users who have a review running: two at once could each save the same
        fact, since neither would see the other's entry.
        """
        pool = await self._get_pool()
        await pool.execute(
            """
            DELETE FROM chat_memory_reviews
            WHERE due_at <= NOW() AND attempts >= $1
              AND (lease_expires_at IS NULL OR lease_expires_at <= NOW())
            """,
            MAX_ATTEMPTS,
        )
        row = await pool.fetchrow(
            """
            UPDATE chat_memory_reviews
            SET claim_token = $1, lease_expires_at = NOW() + $2, attempts = attempts + 1
            WHERE chat_id = (
                SELECT r.chat_id FROM chat_memory_reviews r
                WHERE r.due_at <= NOW()
                  AND (r.lease_expires_at IS NULL OR r.lease_expires_at <= NOW())
                  AND NOT EXISTS (
                      SELECT 1 FROM chat_memory_reviews running
                      WHERE running.user_id = r.user_id
                        AND running.lease_expires_at > NOW()
                  )
                ORDER BY r.due_at
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            RETURNING chat_id, user_id, reviewed_seq, due_at, forgotten, attempts,
                      claim_token
            """,
            str(ULID()),
            lease,
        )
        return ReviewClaim(**dict(row)) if row is not None else None

    async def is_current(self, claim: ReviewClaim) -> bool:
        """False once the lease is lost, the review dropped, or an entry deleted since."""
        pool = await self._get_pool()
        current = await pool.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM chat_memory_reviews
                WHERE chat_id = $1 AND claim_token = $2 AND lease_expires_at > NOW()
                  AND forgotten = $3::text[]
            )
            """,
            claim.chat_id,
            claim.claim_token,
            claim.forgotten,
        )
        return bool(current)

    async def finish(
        self, claim: ReviewClaim, read_to_seq: int, more: bool, quiet: timedelta
    ) -> None:
        """Remove a finished review, or keep it for the messages it didn't read.

        `more` means unread messages were already there; they are due right away.
        """
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """
                UPDATE chat_memory_reviews
                SET reviewed_seq = $3, attempts = 0,
                    claim_token = NULL, lease_expires_at = NULL,
                    due_at = CASE WHEN $4 THEN NOW() ELSE NOW() + $5 END
                WHERE chat_id = $1 AND claim_token = $2 AND ($4 OR due_at > $6)
                """,
                claim.chat_id,
                claim.claim_token,
                read_to_seq,
                more,
                quiet,
                claim.due_at,
            )
            await conn.execute(
                "DELETE FROM chat_memory_reviews WHERE chat_id = $1 AND claim_token = $2",
                claim.chat_id,
                claim.claim_token,
            )

    async def retry(self, claim: ReviewClaim, delay: timedelta) -> None:
        """Give the claim back. `claim` drops the review once its attempts are used up."""
        pool = await self._get_pool()
        await pool.execute(
            """
            UPDATE chat_memory_reviews
            SET claim_token = NULL, lease_expires_at = NULL,
                due_at = GREATEST(due_at, NOW() + $3)
            WHERE chat_id = $1 AND claim_token = $2
            """,
            claim.chat_id,
            claim.claim_token,
            delay,
        )
