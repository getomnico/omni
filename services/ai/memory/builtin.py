"""The built-in memory provider, backed by the `memories` table in Postgres."""

import logging
from dataclasses import replace

from db.memories import MemoriesRepository

from .block import BLOCK_MAX_CHARS, build_memory_block
from .interface import DEFAULT_LIST_LIMIT, DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT
from .types import (
    Memory,
    MemoryAuthor,
    MemoryHit,
    MemoryKind,
    MemoryLocation,
    MemoryRevision,
    MemoryView,
    SaveMemoryRequest,
    SaveMemoryResult,
)

logger = logging.getLogger(__name__)

SIMILAR_ON_SAVE = 3


class PostgresMemoryProvider:
    def __init__(self, repository: MemoriesRepository | None = None):
        self.repository = repository or MemoriesRepository()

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
        try:
            similar = await self._similar_to(result.memory)
        except Exception:
            # The save is already committed, so it must be reported as done.
            logger.exception("Similar-entry search failed for %s", result.memory.id)
            return result
        return replace(result, similar=similar)

    async def _similar_to(self, saved: Memory) -> list[Memory]:
        # Compared with what a chat in the entry's location sees: a project entry
        # against the user's own entries and that project's.
        hits = await self.repository.search(
            saved.user_id,
            f"{saved.subject} {saved.content}",
            MemoryView.chat(saved.location.project_id),
            limit=SIMILAR_ON_SAVE,
            exclude_id=saved.id,
        )
        return [hit.memory for hit in hits]

    async def delete(self, user_id: str, memory_id: str, view: MemoryView) -> bool:
        return await self.repository.delete(user_id, memory_id, view)

    async def delete_all(self, user_id: str, location: MemoryLocation | None) -> int:
        return await self.repository.delete_all(user_id, location)

    async def list_entries(
        self,
        user_id: str,
        location: MemoryLocation | None = None,
        kind: MemoryKind | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
        offset: int = 0,
    ) -> list[Memory]:
        return await self.repository.list_entries(
            user_id, location, kind, limit, offset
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
        return await self.repository.restore_revision(
            user_id, memory_id, revision_id, view, author
        )

    async def sweep_expired(self) -> int:
        return await self.repository.delete_expired()

    async def on_chat_finished(
        self, user_id: str, chat_id: str, project_id: str | None
    ) -> None:
        return None

    async def on_chat_deleted(self, user_id: str, chat_id: str) -> None:
        return None

    async def on_user_deleted(self, user_id: str) -> None:
        return None
