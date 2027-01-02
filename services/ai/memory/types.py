"""Domain types for the built-in memory: entries, revisions, writes and errors.

Shared by the `MemoryProvider` protocol in `memory.interface` and the
Postgres repository, so that any provider returns the same shapes.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

SUBJECT_MAX_CHARS = 120
CONTENT_MAX_CHARS = 2000
CORE_CONTENT_MAX_CHARS = 500
CORE_MAX_ENTRIES = 40
# Counts subject and content, so the always-loaded block stays near its budget.
CORE_MAX_CHARS = 4000
USER_NOTES_MAX = 500
PROJECT_NOTES_MAX = 200
REVISIONS_KEPT = 10
SEARCH_MAX_TERMS = 40


class MemoryScope(StrEnum):
    USER = "user"
    PROJECT = "project"


class MemoryKind(StrEnum):
    CORE = "core"
    NOTE = "note"


class MemorySource(StrEnum):
    ASSISTANT = "assistant"
    USER = "user"
    IMPORT = "import"


@dataclass(frozen=True)
class MemoryLocation:
    """Where an entry lives: the user's own memory, or one of their projects."""

    scope: MemoryScope
    project_id: str | None = None

    def __post_init__(self) -> None:
        if (self.scope == MemoryScope.PROJECT) != (self.project_id is not None):
            raise ValueError(
                "project_id is required for project scope and not allowed for user scope"
            )

    @classmethod
    def user(cls) -> "MemoryLocation":
        return cls(MemoryScope.USER)

    @classmethod
    def project(cls, project_id: str) -> "MemoryLocation":
        return cls(MemoryScope.PROJECT, project_id)

    @classmethod
    def of_chat(cls, project_id: str | None) -> "MemoryLocation":
        """The only place a chat saves to, so that a project's facts stay inside it."""
        return cls.user() if project_id is None else cls.project(project_id)


@dataclass(frozen=True)
class MemoryView:
    """Which entries a caller may read or change.

    A chat sees the user's own entries plus those of its project, if any. The
    settings pages see every entry the user owns.
    """

    project_id: str | None = None
    all_projects: bool = False

    @classmethod
    def chat(cls, project_id: str | None) -> "MemoryView":
        return cls(project_id=project_id)

    @classmethod
    def everything(cls) -> "MemoryView":
        return cls(all_projects=True)

    def allows(self, location: MemoryLocation) -> bool:
        return (
            self.all_projects
            or location.scope == MemoryScope.USER
            or location.project_id == self.project_id
        )


@dataclass(frozen=True)
class Memory:
    id: str
    user_id: str
    location: MemoryLocation
    created_by: str | None
    updated_by: str | None
    kind: MemoryKind
    subject: str
    content: str
    # Stays `user` once the user has written the entry, so that it is never evicted.
    source: MemorySource
    source_chat_id: str | None
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class MemoryRevision:
    """A replaced version of an entry, as it was before the replacement."""

    id: str
    memory_id: str
    subject: str
    content: str
    source: MemorySource
    written_by: str | None
    source_chat_id: str | None
    written_at: datetime
    replaced_at: datetime


@dataclass(frozen=True)
class MemoryHit:
    memory: Memory
    score: float


@dataclass(frozen=True)
class MemoryAuthor:
    """Who caused a write and from which chat, recorded on the entry and its revisions."""

    user_id: str
    source: MemorySource
    chat_id: str | None = None


@dataclass(frozen=True)
class SaveMemoryRequest:
    """A write to the caller's memory.

    With `memory_id`, the entry with that id is replaced. Without it, the
    entry with the same subject in the same location and kind is replaced,
    or a new one is created. Both the entry replaced and `location` must be
    within `view`.

    A replacement keeps the entry's expiry unless `expires_at` sets a new one
    or `clear_expiry` removes it.
    """

    user_id: str
    view: MemoryView
    location: MemoryLocation
    kind: MemoryKind
    subject: str
    content: str
    author: MemoryAuthor
    memory_id: str | None = None
    expires_at: datetime | None = None
    clear_expiry: bool = False
    # Refuse the write instead of replacing an entry that has the same subject.
    create_only: bool = False
    # False to refuse a note that only fits by pushing another one out.
    may_evict: bool = True


@dataclass(frozen=True)
class SaveMemoryResult:
    memory: Memory
    created: bool
    evicted: list[Memory]
    # Other entries close to the saved one, so the model can merge them.
    similar: list[Memory] = field(default_factory=list)


class MemoryStoreError(Exception):
    """Base class for refusals the caller can show to the model or the user."""


class MemoryValidationError(MemoryStoreError):
    pass


class MemoryNotFoundError(MemoryStoreError):
    pass


class MemorySubjectConflictError(MemoryStoreError):
    def __init__(self, existing: Memory):
        super().__init__(
            f"Another {existing.kind} entry already has the subject {existing.subject!r}"
        )
        self.existing = existing


class CoreMemoryFullError(MemoryStoreError):
    """The location's core entries would exceed the entry or character cap.

    Carries the current core entries so the model can merge or shorten them.
    """

    def __init__(self, location: MemoryLocation, core_entries: list[Memory]):
        super().__init__(
            f"Core memory is full ({CORE_MAX_ENTRIES} entries, "
            f"{CORE_MAX_CHARS} characters). Merge or shorten an entry, or save "
            "this as a note."
        )
        self.location = location
        self.core_entries = core_entries


class NotesFullError(MemoryStoreError):
    """The notes cap is reached and every remaining note was written by the user."""

    def __init__(self, location: MemoryLocation, limit: int):
        super().__init__(
            f"Notes are full ({limit} entries) and all of them were written by the "
            "user, so none can be removed automatically. Delete or merge a note first."
        )
        self.location = location
        self.limit = limit


def notes_limit(location: MemoryLocation) -> int:
    if location.scope == MemoryScope.PROJECT:
        return PROJECT_NOTES_MAX
    return USER_NOTES_MAX
