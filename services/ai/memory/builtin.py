"""The built-in memory provider, backed by the `memories` table in Postgres."""

import logging
from dataclasses import replace
from datetime import timedelta

from db.chats import ChatsRepository
from db.memories import MemoriesRepository
from db.memory_reviews import MemoryReviewsRepository

from .block import BLOCK_MAX_CHARS, build_memory_block
from .interface import DEFAULT_LIST_LIMIT, DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT
from .types import (
    Memory,
    MemoryAuthor,
    MemoryHit,
    MemoryKind,
    MemoryLocation,
    MemoryRevision,
    MemorySource,
    MemoryView,
    SaveMemoryRequest,
    SaveMemoryResult,
)

logger = logging.getLogger(__name__)

SIMILAR_ON_SAVE = 3

# A chat is reviewed for things to remember once nobody has written in it for this long.
REVIEW_QUIET_PERIOD = timedelta(minutes=10)
# A chat that never goes quiet is reviewed whenever this many user messages wait.
REVIEW_MAX_MESSAGES = 10


class PostgresMemoryProvider:
    def __init__(self, repository: MemoriesRepository | None = None):
        self.repository = repository or MemoriesRepository()
        self.chats = ChatsRepository(self.repository.pool)
        self.reviews = MemoryReviewsRepository(self.repository.pool)

    async def build_block(self, user_id: str, project_id: str | None) -> str | None:
        view = MemoryView.chat(project_id)
        core = await self.repository.list_visible(user_id, view, MemoryKind.CORE)
        # A subject line is at least a few characters, so this is more than can ever fit.
        notes = await self.repository.list_visible(
            user_id, view, MemoryKind.NOTE, limit=BLOCK_MAX_CHARS // 4
        )
        total_notes = await self.repository.count_visible(
            user_id, view, MemoryKind.NOTE
        )
        return build_memory_block(core, notes, total_notes)

    async def search(
        self,
        user_id: str,
        view: MemoryView,
        query: str,
        kind: MemoryKind | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[MemoryHit]:
        hits = await self.repository.search(
            user_id,
            query,
            view,
            limit=max(1, min(limit, MAX_SEARCH_LIMIT)),
            kind=kind,
        )
        await self.repository.mark_used(user_id, [hit.memory.id for hit in hits])
        return hits

    async def save(self, request: SaveMemoryRequest) -> SaveMemoryResult:
        result = await self.repository.save(request)
        # A chat already sees its own saves as tool calls, but an edit the user
        # makes elsewhere has to reach the chats that show the old text.
        if request.author.source == MemorySource.USER:
            await self.chats.clear_memory_snapshots(request.user_id)
        try:
            similar = await self._similar_to(result.memory)
        except Exception:
            # The save is already committed, so it must be reported as done.
            logger.exception("Similar-entry search failed for %s", result.memory.id)
            return result
        return replace(result, similar=similar)

    async def _similar_to(self, saved: Memory) -> list[Memory]:
        # Only entries in the same place. Merging a general entry into a project's would
        # lose it everywhere else.
        hits = await self.repository.search(
            saved.user_id,
            f"{saved.subject} {saved.content}",
            MemoryView.chat(saved.location.project_id),
            limit=SIMILAR_ON_SAVE,
            exclude_id=saved.id,
        )
        return [hit.memory for hit in hits if hit.memory.location == saved.location]

    async def delete(self, user_id: str, memory_id: str, view: MemoryView) -> bool:
        deleted = await self.repository.delete(user_id, memory_id, view)
        # Also when nothing was deleted, so that a retry finishes the job if an
        # earlier attempt deleted the entry and then failed here.
        await self.chats.clear_memory_snapshots(user_id)
        return deleted

    async def delete_all(self, user_id: str, location: MemoryLocation | None) -> int:
        deleted = await self.repository.delete_all(user_id, location)
        await self.chats.clear_memory_snapshots(user_id)
        return deleted

    async def list_entries(
        self,
        user_id: str,
        location: MemoryLocation | None = None,
        kind: MemoryKind | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
        offset: int = 0,
        text: str | None = None,
    ) -> list[Memory]:
        return await self.repository.list_entries(
            user_id, location, kind, limit, offset, text
        )

    async def get(
        self, user_id: str, memory_id: str, view: MemoryView
    ) -> Memory | None:
        return await self.repository.get(user_id, memory_id, view)

    async def list_revisions(
        self, user_id: str, memory_id: str, view: MemoryView
    ) -> list[MemoryRevision]:
        return await self.repository.list_revisions(user_id, memory_id, view)

    async def restore_revision(
        self,
        user_id: str,
        memory_id: str,
        revision_id: str,
        view: MemoryView,
        author: MemoryAuthor,
    ) -> SaveMemoryResult:
        result = await self.repository.restore_revision(
            user_id, memory_id, revision_id, view, author
        )
        await self.chats.clear_memory_snapshots(user_id)
        return result

    async def sweep_expired(self) -> int:
        return await self.repository.delete_expired()

    async def on_turn_started(
        self,
        user_id: str,
        chat_id: str,
        project_id: str | None,
        message_seq: int | None,
    ) -> None:
        # A resumed turn's question was queued when it was asked. The chat may have left
        # a project since, so queueing it again could save that project's facts outside.
        if message_seq is not None:
            # Queued before the reply, so a turn that is stopped or crashes is reviewed too.
            await self.reviews.add(
                user_id, chat_id, project_id, message_seq - 1, REVIEW_QUIET_PERIOD
            )
        await self.reviews.postpone(chat_id, REVIEW_QUIET_PERIOD, REVIEW_MAX_MESSAGES)

    async def on_turn_without_memory(self, user_id: str, chat_id: str) -> None:
        # Otherwise this turn would be read if memory is back on before the review runs.
        await self.reviews.drop(chat_id)

    async def on_chat_finished(
        self, user_id: str, chat_id: str, project_id: str | None
    ) -> None:
        await self.reviews.postpone(chat_id, REVIEW_QUIET_PERIOD, REVIEW_MAX_MESSAGES)

    async def on_chat_deleted(self, user_id: str, chat_id: str) -> None:
        return None

    async def on_user_deleted(self, user_id: str) -> None:
        return None
