"""Domain types for the built-in memory: entries, revisions, writes and errors.

Shared by the `MemoryProvider` protocol in `memory.interface` and the
Postgres repository, so that any provider returns the same shapes.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from asyncpg import Record

SUBJECT_MAX_CHARS = 120
CONTENT_MAX_CHARS = 2000
CORE_CONTENT_MAX_CHARS = 500
CORE_MAX_ENTRIES = 40
# Counts subject and content, so the always-loaded block stays near its budget.
CORE_MAX_CHARS = 4000
USER_NOTES_MAX = 500
PROJECT_NOTES_MAX = 200
REVISIONS_KEPT = 10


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


@dataclass(frozen=True)
class Memory:
    id: str
    user_id: str
    location: MemoryLocation
    created_by: str | None
    kind: MemoryKind
    subject: str
    content: str
    source: MemorySource
    source_chat_id: str | None
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: Record) -> "Memory":
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            location=MemoryLocation(MemoryScope(row["scope"]), row["project_id"]),
            created_by=row["created_by"],
            kind=MemoryKind(row["kind"]),
            subject=row["subject"],
            content=row["content"],
            source=MemorySource(row["source"]),
            source_chat_id=row["source_chat_id"],
            expires_at=row["expires_at"],
            last_used_at=row["last_used_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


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

    @classmethod
    def from_row(cls, row: Record) -> "MemoryRevision":
        return cls(
            id=row["id"],
            memory_id=row["memory_id"],
            subject=row["subject"],
            content=row["content"],
            source=MemorySource(row["source"]),
            written_by=row["written_by"],
            source_chat_id=row["source_chat_id"],
            written_at=row["written_at"],
            replaced_at=row["replaced_at"],
        )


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
    or a new one is created.
    """

    user_id: str
    location: MemoryLocation
    kind: MemoryKind
    subject: str
    content: str
    author: MemoryAuthor
    memory_id: str | None = None
    expires_at: datetime | None = None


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
