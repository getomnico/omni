"""The memory provider seam.

Tools, routes and the web app reach memory only through `MemoryProvider`,
never the tables, so a more elaborate implementation can replace the
built-in one without touching its callers.
"""

from typing import Protocol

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

DEFAULT_SEARCH_LIMIT = 8
MAX_SEARCH_LIMIT = 20
DEFAULT_LIST_LIMIT = 50


class MemoryProvider(Protocol):
    """Every method is scoped to `user_id`, which callers take from the request context.

    `view` limits what a call may read or change: a chat passes
    `MemoryView.chat(project_id)`, the settings pages `MemoryView.everything()`.

    Deleting or restoring an entry, or a save by the user, makes the user's chats
    build their block again on their next turn, so nothing forgotten or corrected
    stays in an older chat.
    """

    async def build_block(self, user_id: str, project_id: str | None) -> str | None:
        """The always-loaded block for a new chat, or None when there is nothing to show."""
        ...

    async def search(
        self,
        user_id: str,
        view: MemoryView,
        query: str,
        kind: MemoryKind | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[MemoryHit]:
        """Entries matching `query`, best first. Marks them as used."""
        ...

    async def save(self, request: SaveMemoryRequest) -> SaveMemoryResult:
        """Create or replace an entry; see `SaveMemoryRequest`.

        Raises a `MemoryStoreError` subclass when the write is refused.
        """
        ...

    async def delete(self, user_id: str, memory_id: str, view: MemoryView) -> bool: ...

    async def delete_all(self, user_id: str, location: MemoryLocation | None) -> int:
        """Delete every entry in `location`, or all of the user's entries when it is None."""
        ...

    async def list_entries(
        self,
        user_id: str,
        location: MemoryLocation | None = None,
        kind: MemoryKind | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
        offset: int = 0,
        text: str | None = None,
    ) -> list[Memory]:
        """Entries for the settings page, newest first."""
        ...

    async def get(
        self, user_id: str, memory_id: str, view: MemoryView
    ) -> Memory | None: ...

    async def list_revisions(
        self, user_id: str, memory_id: str, view: MemoryView
    ) -> list[MemoryRevision]:
        """Earlier versions of an entry, newest first."""
        ...

    async def restore_revision(
        self,
        user_id: str,
        memory_id: str,
        revision_id: str,
        view: MemoryView,
        author: MemoryAuthor,
    ) -> SaveMemoryResult: ...

    async def sweep_expired(self) -> int:
        """Delete entries past their expiry. Returns how many were deleted."""
        ...

    async def on_turn_started(
        self,
        user_id: str,
        chat_id: str,
        project_id: str | None,
        message_seq: int | None,
    ) -> None:
        """Called as a turn of a chat with memory on starts.

        `message_seq` is the `message_seq_num` of the user message it answers, or None
        if it resumes an earlier turn.
        """
        ...

    async def on_turn_without_memory(self, user_id: str, chat_id: str) -> None:
        """Called instead of `on_turn_started` when memory is off."""
        ...

    async def on_chat_finished(
        self, user_id: str, chat_id: str, project_id: str | None
    ) -> None:
        """Called after each completed chat turn."""
        ...

    async def on_chat_deleted(self, user_id: str, chat_id: str) -> None: ...

    async def on_user_deleted(self, user_id: str) -> None: ...
