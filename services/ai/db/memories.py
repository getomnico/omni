"""Storage for the built-in memory: the `memories` and `memory_revisions` tables.

omni-ai is the only writer of both tables. Every read and write is scoped by
the owner's user id, which callers take from the request context and never
from model input.
"""

from datetime import UTC, datetime
from typing import TypeVar

from asyncpg import Connection, Pool, UniqueViolationError
from asyncpg.pool import PoolConnectionProxy
from ulid import ULID

from memory.types import (
    CONTENT_MAX_CHARS,
    CORE_CONTENT_MAX_CHARS,
    CORE_MAX_CHARS,
    CORE_MAX_ENTRIES,
    REVISIONS_KEPT,
    SUBJECT_MAX_CHARS,
    CoreMemoryFullError,
    Memory,
    MemoryAuthor,
    MemoryHit,
    MemoryKind,
    MemoryLocation,
    MemoryNotFoundError,
    MemoryRevision,
    MemoryScope,
    MemorySource,
    MemorySubjectConflictError,
    MemoryValidationError,
    NotesFullError,
    SaveMemoryRequest,
    SaveMemoryResult,
    notes_limit,
)

from .connection import get_db_pool

_COLUMNS = """
    id, user_id, scope, project_id, created_by, kind, subject, content, source,
    source_chat_id, expires_at, last_used_at, created_at, updated_at
"""

_REVISION_COLUMNS = """
    id, memory_id, subject, content, source, written_by, source_chat_id,
    written_at, replaced_at
"""

_LIVE = "(expires_at IS NULL OR expires_at > NOW())"

# The user's own entries, plus those of the given project when there is one.
_VISIBLE_FROM = (
    "(scope = 'user' OR ($2::varchar IS NOT NULL AND project_id = $2::varchar))"
)

Conn = Connection | PoolConnectionProxy
T = TypeVar("T")

_EVICTABLE_SOURCES = [MemorySource.ASSISTANT.value, MemorySource.IMPORT.value]


class MemoriesRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def search(
        self,
        user_id: str,
        query: str,
        project_id: str | None,
        limit: int,
        kind: MemoryKind | None = None,
        exclude_id: str | None = None,
    ) -> list[MemoryHit]:
        """BM25 over subject and content, ranked by score, newer first on ties.

        `project_id` is the project of the chat asking, if any: user-scope
        entries are always searched, project entries only for that project.
        """
        if not query.strip():
            return []
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_COLUMNS}, pdb.score(id) AS score
            FROM memories
            WHERE (
                    subject ||| $3
                    OR subject::pdb.alias('subject_en') ||| $3
                    OR content ||| $3
                    OR content::pdb.alias('content_en') ||| $3
                  )
              AND user_id = $1
              AND {_VISIBLE_FROM}
              AND ($4::text IS NULL OR kind = $4::text)
              AND ($5::varchar IS NULL OR id <> $5::varchar)
              AND {_LIVE}
            ORDER BY score DESC, updated_at DESC
            LIMIT $6
            """,
            user_id,
            project_id,
            query,
            kind.value if kind else None,
            exclude_id,
            limit,
        )
        return [
            MemoryHit(memory=Memory.from_row(row), score=row["score"]) for row in rows
        ]

    async def mark_used(self, user_id: str, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        pool = await self._get_pool()
        await pool.execute(
            "UPDATE memories SET last_used_at = NOW() WHERE user_id = $1 AND id = ANY($2::varchar[])",
            user_id,
            memory_ids,
        )

    async def get(self, user_id: str, memory_id: str) -> Memory | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            f"SELECT {_COLUMNS} FROM memories WHERE id = $1 AND user_id = $2 AND {_LIVE}",
            memory_id,
            user_id,
        )
        return Memory.from_row(row) if row else None

    async def list_entries(
        self,
        user_id: str,
        location: MemoryLocation | None,
        kind: MemoryKind | None,
        limit: int,
        offset: int,
    ) -> list[Memory]:
        """Entries for the settings page, newest first. No location means all of the user's."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_COLUMNS}
            FROM memories
            WHERE user_id = $1
              AND ($2::text IS NULL OR (scope = $2::text AND project_id IS NOT DISTINCT FROM $3::varchar))
              AND ($4::text IS NULL OR kind = $4::text)
              AND {_LIVE}
            ORDER BY updated_at DESC, id DESC
            LIMIT $5 OFFSET $6
            """,
            user_id,
            location.scope.value if location else None,
            location.project_id if location else None,
            kind.value if kind else None,
            limit,
            offset,
        )
        return [Memory.from_row(row) for row in rows]

    async def list_visible(
        self,
        user_id: str,
        project_id: str | None,
        kind: MemoryKind,
        limit: int | None = None,
    ) -> list[Memory]:
        """Entries a chat in `project_id` (or outside projects) can see, most recently used first."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_COLUMNS}
            FROM memories
            WHERE user_id = $1
              AND {_VISIBLE_FROM}
              AND kind = $3
              AND {_LIVE}
            ORDER BY COALESCE(last_used_at, updated_at) DESC, id DESC
            LIMIT $4
            """,
            user_id,
            project_id,
            kind.value,
            limit,
        )
        return [Memory.from_row(row) for row in rows]

    async def count_visible(
        self, user_id: str, project_id: str | None, kind: MemoryKind
    ) -> int:
        pool = await self._get_pool()
        count = await pool.fetchval(
            f"""
            SELECT COUNT(*) FROM memories
            WHERE user_id = $1 AND {_VISIBLE_FROM} AND kind = $3 AND {_LIVE}
            """,
            user_id,
            project_id,
            kind.value,
        )
        return _required(count)

    async def save(self, request: SaveMemoryRequest) -> SaveMemoryResult:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _lock_user(conn, request.user_id)
            return await _save_locked(conn, request)

    async def delete(self, user_id: str, memory_id: str) -> bool:
        pool = await self._get_pool()
        result = await pool.execute(
            "DELETE FROM memories WHERE id = $1 AND user_id = $2",
            memory_id,
            user_id,
        )
        return result != "DELETE 0"

    async def delete_all(self, user_id: str, location: MemoryLocation | None) -> int:
        pool = await self._get_pool()
        result = await pool.execute(
            """
            DELETE FROM memories
            WHERE user_id = $1
              AND ($2::text IS NULL OR (scope = $2::text AND project_id IS NOT DISTINCT FROM $3::varchar))
            """,
            user_id,
            location.scope.value if location else None,
            location.project_id if location else None,
        )
        return int(result.split()[-1])

    async def delete_expired(self) -> int:
        pool = await self._get_pool()
        result = await pool.execute("DELETE FROM memories WHERE expires_at <= NOW()")
        return int(result.split()[-1])

    async def list_revisions(
        self, user_id: str, memory_id: str
    ) -> list[MemoryRevision]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            """
            SELECT r.id, r.memory_id, r.subject, r.content, r.source, r.written_by,
                   r.source_chat_id, r.written_at, r.replaced_at
            FROM memory_revisions r
            JOIN memories m ON m.id = r.memory_id
            WHERE r.memory_id = $1 AND m.user_id = $2
            ORDER BY r.replaced_at DESC, r.id DESC
            """,
            memory_id,
            user_id,
        )
        return [MemoryRevision.from_row(row) for row in rows]

    async def restore_revision(
        self,
        user_id: str,
        memory_id: str,
        revision_id: str,
        author: MemoryAuthor,
    ) -> SaveMemoryResult:
        """Put a revision's subject and content back. The current text becomes a revision itself."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _lock_user(conn, user_id)
            current = await _get_for_update(conn, user_id, memory_id)
            if current is None:
                raise MemoryNotFoundError(f"No memory with id {memory_id}")
            row = await conn.fetchrow(
                f"SELECT {_REVISION_COLUMNS} FROM memory_revisions WHERE id = $1 AND memory_id = $2",
                revision_id,
                memory_id,
            )
            if row is None:
                raise MemoryNotFoundError(
                    f"No revision {revision_id} for memory {memory_id}"
                )
            revision = MemoryRevision.from_row(row)
            return await _save_locked(
                conn,
                SaveMemoryRequest(
                    user_id=user_id,
                    location=current.location,
                    kind=current.kind,
                    subject=revision.subject,
                    content=revision.content,
                    author=author,
                    memory_id=memory_id,
                    expires_at=current.expires_at,
                ),
            )


def _required(value: T | None) -> T:
    """For rows a statement always returns, such as INSERT ... RETURNING and COUNT(*)."""
    if value is None:
        raise RuntimeError("Expected a row from the database, got none")
    return value


async def _lock_user(conn: Conn, user_id: str) -> None:
    """Serialize writes per user, so cap checks and eviction see a stable count."""
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('memories:' || $1, 0))",
        user_id,
    )


async def _get_for_update(conn: Conn, user_id: str, memory_id: str) -> Memory | None:
    row = await conn.fetchrow(
        f"SELECT {_COLUMNS} FROM memories WHERE id = $1 AND user_id = $2 AND {_LIVE} FOR UPDATE",
        memory_id,
        user_id,
    )
    return Memory.from_row(row) if row else None


async def _find_by_subject(
    conn: Conn,
    user_id: str,
    location: MemoryLocation,
    kind: MemoryKind,
    subject: str,
) -> Memory | None:
    row = await conn.fetchrow(
        f"""
        SELECT {_COLUMNS} FROM memories
        WHERE user_id = $1 AND scope = $2 AND project_id IS NOT DISTINCT FROM $3::varchar
          AND kind = $4 AND lower(subject) = lower($5)
        FOR UPDATE
        """,
        user_id,
        location.scope.value,
        location.project_id,
        kind.value,
        subject,
    )
    return Memory.from_row(row) if row else None


async def _list_in_location(
    conn: Conn,
    user_id: str,
    location: MemoryLocation,
    kind: MemoryKind,
) -> list[Memory]:
    rows = await conn.fetch(
        f"""
        SELECT {_COLUMNS} FROM memories
        WHERE user_id = $1 AND scope = $2 AND project_id IS NOT DISTINCT FROM $3::varchar
          AND kind = $4
        ORDER BY created_at, id
        """,
        user_id,
        location.scope.value,
        location.project_id,
        kind.value,
    )
    return [Memory.from_row(row) for row in rows]


def _validate(request: SaveMemoryRequest) -> tuple[str, str]:
    subject = request.subject.strip()
    content = request.content.strip()
    if not subject:
        raise MemoryValidationError("Subject must not be empty")
    if len(subject) > SUBJECT_MAX_CHARS:
        raise MemoryValidationError(
            f"Subject is longer than {SUBJECT_MAX_CHARS} characters"
        )
    if not content:
        raise MemoryValidationError("Content must not be empty")
    max_content = (
        CORE_CONTENT_MAX_CHARS if request.kind == MemoryKind.CORE else CONTENT_MAX_CHARS
    )
    if len(content) > max_content:
        raise MemoryValidationError(
            f"{request.kind.value.capitalize()} entries are limited to {max_content} characters"
        )
    if request.expires_at is not None and request.expires_at <= datetime.now(UTC):
        raise MemoryValidationError("expires_at must be in the future")
    return subject, content


async def _check_project(conn: Conn, user_id: str, location: MemoryLocation) -> None:
    if location.scope != MemoryScope.PROJECT:
        return
    owned = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM projects WHERE id = $1 AND user_id = $2 AND is_deleted = FALSE)",
        location.project_id,
        user_id,
    )
    if not owned:
        raise MemoryValidationError("Project not found")


def _core_chars(entry_subject: str, entry_content: str) -> int:
    return len(entry_subject) + len(entry_content)


async def _check_core_cap(
    conn: Conn,
    request: SaveMemoryRequest,
    target_id: str | None,
    subject: str,
    content: str,
) -> None:
    current = await _list_in_location(
        conn, request.user_id, request.location, MemoryKind.CORE
    )
    others = [m for m in current if m.id != target_id]
    total_chars = sum(_core_chars(m.subject, m.content) for m in others) + _core_chars(
        subject, content
    )
    if len(others) + 1 > CORE_MAX_ENTRIES or total_chars > CORE_MAX_CHARS:
        raise CoreMemoryFullError(request.location, current)


async def _make_room_for_note(conn: Conn, request: SaveMemoryRequest) -> list[Memory]:
    """Evict least recently used notes until one more fits. Never evicts user-written notes."""
    limit = notes_limit(request.location)
    count = await conn.fetchval(
        """
        SELECT COUNT(*) FROM memories
        WHERE user_id = $1 AND scope = $2 AND project_id IS NOT DISTINCT FROM $3::varchar
          AND kind = 'note'
        """,
        request.user_id,
        request.location.scope.value,
        request.location.project_id,
    )
    excess = _required(count) + 1 - limit
    if excess <= 0:
        return []
    rows = await conn.fetch(
        f"""
        DELETE FROM memories
        WHERE id IN (
            SELECT id FROM memories
            WHERE user_id = $1 AND scope = $2 AND project_id IS NOT DISTINCT FROM $3::varchar
              AND kind = 'note' AND source = ANY($4::text[])
            ORDER BY COALESCE(last_used_at, created_at), created_at, id
            LIMIT $5
        )
        RETURNING {_COLUMNS}
        """,
        request.user_id,
        request.location.scope.value,
        request.location.project_id,
        _EVICTABLE_SOURCES,
        excess,
    )
    if len(rows) < excess:
        raise NotesFullError(request.location, limit)
    return [Memory.from_row(row) for row in rows]


async def _save_locked(conn: Conn, request: SaveMemoryRequest) -> SaveMemoryResult:
    subject, content = _validate(request)
    await _check_project(conn, request.user_id, request.location)
    await conn.execute(
        "DELETE FROM memories WHERE user_id = $1 AND expires_at <= NOW()",
        request.user_id,
    )

    if request.memory_id is not None:
        target = await _get_for_update(conn, request.user_id, request.memory_id)
        if target is None:
            raise MemoryNotFoundError(f"No memory with id {request.memory_id}")
    else:
        target = await _find_by_subject(
            conn, request.user_id, request.location, request.kind, subject
        )

    if target is not None:
        clash = await _find_by_subject(
            conn, request.user_id, request.location, request.kind, subject
        )
        if clash is not None and clash.id != target.id:
            raise MemorySubjectConflictError(clash)

    moves_bucket = target is None or (
        target.kind != request.kind or target.location != request.location
    )
    if request.kind == MemoryKind.CORE:
        await _check_core_cap(
            conn, request, target.id if target else None, subject, content
        )
    evicted = (
        await _make_room_for_note(conn, request)
        if request.kind == MemoryKind.NOTE and moves_bucket
        else []
    )

    try:
        if target is None:
            row = await conn.fetchrow(
                f"""
                INSERT INTO memories (
                    id, user_id, scope, project_id, created_by, kind, subject, content,
                    source, source_chat_id, expires_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                RETURNING {_COLUMNS}
                """,
                str(ULID()),
                request.user_id,
                request.location.scope.value,
                request.location.project_id,
                request.author.user_id,
                request.kind.value,
                subject,
                content,
                request.author.source.value,
                request.author.chat_id,
                request.expires_at,
            )
            return SaveMemoryResult(
                memory=Memory.from_row(_required(row)), created=True, evicted=evicted
            )

        if target.subject != subject or target.content != content:
            await _write_revision(conn, target)
        row = await conn.fetchrow(
            f"""
            UPDATE memories SET
                scope = $2, project_id = $3, created_by = $4, kind = $5, subject = $6,
                content = $7, source = $8, source_chat_id = $9, expires_at = $10,
                updated_at = NOW()
            WHERE id = $1
            RETURNING {_COLUMNS}
            """,
            target.id,
            request.location.scope.value,
            request.location.project_id,
            request.author.user_id,
            request.kind.value,
            subject,
            content,
            request.author.source.value,
            request.author.chat_id,
            request.expires_at,
        )
        return SaveMemoryResult(
            memory=Memory.from_row(_required(row)), created=False, evicted=evicted
        )
    except UniqueViolationError as e:
        # The per-user lock makes this unreachable unless a writer skips the lock.
        raise MemoryValidationError("Another entry already has this subject") from e


async def _write_revision(conn: Conn, previous: Memory) -> None:
    await conn.execute(
        """
        INSERT INTO memory_revisions (
            id, memory_id, subject, content, source, written_by, source_chat_id, written_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        """,
        str(ULID()),
        previous.id,
        previous.subject,
        previous.content,
        previous.source.value,
        previous.created_by,
        previous.source_chat_id,
        previous.updated_at,
    )
    await conn.execute(
        """
        DELETE FROM memory_revisions
        WHERE memory_id = $1
          AND id NOT IN (
              SELECT id FROM memory_revisions
              WHERE memory_id = $1
              ORDER BY replaced_at DESC, id DESC
              LIMIT $2
          )
        """,
        previous.id,
        REVISIONS_KEPT,
    )
