"""The built-in memory provider, backed by the `memories` table in Postgres."""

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
    MemoryScope,
    SaveMemoryRequest,
    SaveMemoryResult,
)

SIMILAR_ON_SAVE = 3


class PostgresMemoryProvider:
    def __init__(self, repository: MemoriesRepository | None = None):
        self.repository = repository or MemoriesRepository()

    async def build_block(self, user_id: str, project_id: str | None) -> str | None:
        core = await self.repository.list_visible(user_id, project_id, MemoryKind.CORE)
        # A subject line is at least a few characters, so this is more than can ever fit.
        notes = await self.repository.list_visible(
            user_id, project_id, MemoryKind.NOTE, limit=BLOCK_MAX_CHARS // 4
        )
        total_notes = await self.repository.count_visible(
            user_id, project_id, MemoryKind.NOTE
        )
        return build_memory_block(core, notes, total_notes)

    async def search(
        self,
        user_id: str,
        project_id: str | None,
        query: str,
        kind: MemoryKind | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[MemoryHit]:
        hits = await self.repository.search(
            user_id,
            query,
            project_id,
            limit=max(1, min(limit, MAX_SEARCH_LIMIT)),
            kind=kind,
        )
        await self.repository.mark_used(user_id, [hit.memory.id for hit in hits])
        return hits

    async def save(self, request: SaveMemoryRequest) -> SaveMemoryResult:
        result = await self.repository.save(request)
        saved = result.memory
        # Project entries are compared with the user's own entries too, since a
        # chat in that project sees both.
        visible_from = (
            saved.location.project_id
            if saved.location.scope == MemoryScope.PROJECT
            else None
        )
        similar = await self.repository.search(
            request.user_id,
            f"{saved.subject} {saved.content}",
            visible_from,
            limit=SIMILAR_ON_SAVE,
            exclude_id=saved.id,
        )
        return replace(result, similar=[hit.memory for hit in similar])

    async def delete(self, user_id: str, memory_id: str) -> bool:
        return await self.repository.delete(user_id, memory_id)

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

    async def get(self, user_id: str, memory_id: str) -> Memory | None:
        return await self.repository.get(user_id, memory_id)

    async def list_revisions(
        self, user_id: str, memory_id: str
    ) -> list[MemoryRevision]:
        return await self.repository.list_revisions(user_id, memory_id)

    async def restore_revision(
        self,
        user_id: str,
        memory_id: str,
        revision_id: str,
        author: MemoryAuthor,
    ) -> SaveMemoryResult:
        return await self.repository.restore_revision(
            user_id, memory_id, revision_id, author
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
