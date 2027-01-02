"""Storage for the built-in memory: the `memories` and `memory_revisions` tables.

omni-ai is the only writer of both tables. Every read and write is scoped by
the owner's user id, which callers take from the request context and never
from model input.
"""

import unicodedata
from datetime import datetime
from typing import TypeVar

from asyncpg import Connection, Pool, Record, UniqueViolationError
from asyncpg.pool import PoolConnectionProxy
from ulid import ULID

from memory.types import (
    CONTENT_MAX_CHARS,
    CORE_CONTENT_MAX_CHARS,
    CORE_MAX_CHARS,
    CORE_MAX_ENTRIES,
    REVISIONS_KEPT,
    SEARCH_MAX_TERMS,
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
    MemoryView,
    NotesFullError,
    SaveMemoryRequest,
    SaveMemoryResult,
    notes_limit,
)

from .connection import get_db_pool

Conn = Connection | PoolConnectionProxy
T = TypeVar("T")

_COLUMNS = """
    id, user_id, scope, project_id, created_by, updated_by, kind, subject, content,
    source, source_chat_id, expires_at, last_used_at, created_at, updated_at
"""

_REVISION_COLUMNS = """
    r.id, r.memory_id, r.subject, r.content, r.source, r.written_by, r.source_chat_id,
    r.written_at, r.replaced_at
"""

_LIVE = "(expires_at IS NULL OR expires_at > NOW())"


def _visible(all_param: int, project_param: int, prefix: str = "") -> str:
    """SQL for `MemoryView.allows`, with the view's fields bound at the given parameter numbers."""
    return (
        f"(${all_param}::boolean OR {prefix}scope = 'user' "
        f"OR {prefix}project_id = ${project_param}::varchar)"
    )


def _location_matches(scope_param: int, project_param: int) -> str:
    return (
        f"(scope = ${scope_param}::text "
        f"AND project_id IS NOT DISTINCT FROM ${project_param}::varchar)"
    )


_EVICTABLE_SOURCES = [MemorySource.ASSISTANT.value, MemorySource.IMPORT.value]


def _memory_from_row(row: Record) -> Memory:
    return Memory(
        id=row["id"],
        user_id=row["user_id"],
        location=MemoryLocation(MemoryScope(row["scope"]), row["project_id"]),
        created_by=row["created_by"],
        updated_by=row["updated_by"],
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


def _revision_from_row(row: Record) -> MemoryRevision:
    return MemoryRevision(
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


def _deleted_count(status: str) -> int:
    return int(status.split()[-1])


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
        view: MemoryView,
        limit: int,
        kind: MemoryKind | None = None,
        exclude_id: str | None = None,
    ) -> list[MemoryHit]:
        """BM25 over subject and content, ranked by score, newer first on ties.

        Conditions that don't apply are left out rather than switched off by a
        parameter: ParadeDB cannot run such a query once Postgres picks a generic
        plan for it.
        """
        terms = _search_terms(query)
        if not terms:
            return []
        params: list[str | int] = [user_id, terms, limit]
        conditions: list[str] = []

        def bind(value: str) -> str:
            params.append(value)
            return f"${len(params)}"

        if not view.all_projects:
            if view.project_id is None:
                conditions.append("scope = 'user'")
            else:
                conditions.append(
                    f"(scope = 'user' OR project_id = {bind(view.project_id)}::varchar)"
                )
        if kind is not None:
            conditions.append(f"kind = {bind(kind.value)}::text")
        if exclude_id is not None:
            conditions.append(f"id <> {bind(exclude_id)}::varchar")
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_COLUMNS}, pdb.score(id) AS score
            FROM memories
            WHERE (
                    subject ||| $2
                    OR subject::pdb.alias('subject_en') ||| $2
                    OR content ||| $2
                    OR content::pdb.alias('content_en') ||| $2
                  )
              AND user_id = $1
              AND {_LIVE}
              {"".join(f" AND {condition}" for condition in conditions)}
            ORDER BY score DESC, updated_at DESC
            LIMIT $3
            """,
            *params,
        )
        return [
            MemoryHit(memory=_memory_from_row(row), score=row["score"]) for row in rows
        ]

    async def mark_used(self, user_id: str, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        pool = await self._get_pool()
        await pool.execute(
            # Locked in id order, so overlapping searches cannot deadlock.
            """
            UPDATE memories SET last_used_at = NOW()
            WHERE id IN (
                SELECT id FROM memories
                WHERE user_id = $1 AND id = ANY($2::varchar[])
                ORDER BY id FOR UPDATE
            )
            """,
            user_id,
            memory_ids,
        )

    async def get(
        self, user_id: str, memory_id: str, view: MemoryView
    ) -> Memory | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            f"""
            SELECT {_COLUMNS} FROM memories
            WHERE id = $1 AND user_id = $2 AND {_visible(3, 4)} AND {_LIVE}
            """,
            memory_id,
            user_id,
            view.all_projects,
            view.project_id,
        )
        return _memory_from_row(row) if row else None

    async def list_entries(
        self,
        user_id: str,
        location: MemoryLocation | None,
        kind: MemoryKind | None,
        limit: int,
        offset: int,
        text: str | None = None,
    ) -> list[Memory]:
        """Entries for the settings page, newest first. No location means all of the user's.

        `text` keeps entries whose subject or content contains it, ignoring case.
        """
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_COLUMNS}
            FROM memories
            WHERE user_id = $1
              AND ($2::text IS NULL OR {_location_matches(2, 3)})
              AND ($4::text IS NULL OR kind = $4::text)
              AND (
                    $7::text IS NULL
                    OR strpos(lower(subject), lower($7)) > 0
                    OR strpos(lower(content), lower($7)) > 0
                  )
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
            text,
        )
        return [_memory_from_row(row) for row in rows]

    async def list_visible(
        self,
        user_id: str,
        view: MemoryView,
        kind: MemoryKind,
        limit: int | None = None,
    ) -> list[Memory]:
        """Entries within `view`, most recently used first."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_COLUMNS}
            FROM memories
            WHERE user_id = $1
              AND {_visible(2, 3)}
              AND kind = $4
              AND {_LIVE}
            ORDER BY GREATEST(last_used_at, updated_at) DESC, id DESC
            LIMIT $5
            """,
            user_id,
            view.all_projects,
            view.project_id,
            kind.value,
            limit,
        )
        return [_memory_from_row(row) for row in rows]

    async def count_visible(
        self, user_id: str, view: MemoryView, kind: MemoryKind
    ) -> int:
        pool = await self._get_pool()
        count = await pool.fetchval(
            f"""
            SELECT COUNT(*) FROM memories
            WHERE user_id = $1 AND {_visible(2, 3)} AND kind = $4 AND {_LIVE}
            """,
            user_id,
            view.all_projects,
            view.project_id,
            kind.value,
        )
        return _required(count)

    async def save(self, request: SaveMemoryRequest) -> SaveMemoryResult:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _lock_user(conn, request.user_id)
            return await _save_locked(conn, request)

    async def delete(self, user_id: str, memory_id: str, view: MemoryView) -> bool:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            deleted = await conn.fetchrow(
                f"""
                DELETE FROM memories WHERE id = $1 AND user_id = $2 AND {_visible(3, 4)}
                RETURNING subject, content, project_id
                """,
                memory_id,
                user_id,
                view.all_projects,
                view.project_id,
            )
            if deleted is None:
                return False
            # A chat still waiting for its review may hold the fact just deleted. The
            # review reads this text, so a project's stays with the project's chats.
            await conn.execute(
                """
                UPDATE chat_memory_reviews r SET forgotten = array_append(forgotten, $2)
                FROM chats c
                WHERE r.user_id = $1 AND c.id = r.chat_id
                  AND ($3::varchar IS NULL OR c.project_id = $3)
                """,
                user_id,
                f"{deleted['subject']}: {deleted['content']}",
                deleted["project_id"],
            )
        return True

    async def delete_all(self, user_id: str, location: MemoryLocation | None) -> int:
        """Also drops the waiting reviews of these chats, or they would refill the memory."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """
                DELETE FROM chat_memory_reviews r USING chats c
                WHERE r.user_id = $1 AND c.id = r.chat_id
                  AND ($2::varchar IS NULL OR c.project_id = $2)
                """,
                user_id,
                location.project_id if location else None,
            )
            status = await conn.execute(
                f"""
                DELETE FROM memories
                WHERE user_id = $1 AND ($2::text IS NULL OR {_location_matches(2, 3)})
                """,
                user_id,
                location.scope.value if location else None,
                location.project_id if location else None,
            )
        return _deleted_count(status)

    async def delete_expired(self) -> int:
        """Every replica may run this at once: each skips rows another is deleting."""
        pool = await self._get_pool()
        status = await pool.execute(
            """
            DELETE FROM memories WHERE id IN (
                SELECT id FROM memories WHERE expires_at <= NOW()
                FOR UPDATE SKIP LOCKED
            )
            """
        )
        return _deleted_count(status)

    async def list_revisions(
        self, user_id: str, memory_id: str, view: MemoryView
    ) -> list[MemoryRevision]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_REVISION_COLUMNS}
            FROM memory_revisions r
            JOIN memories m ON m.id = r.memory_id
            WHERE r.memory_id = $1 AND m.user_id = $2 AND {_visible(3, 4, "m.")}
              AND (m.expires_at IS NULL OR m.expires_at > NOW())
            ORDER BY r.replaced_at DESC, r.id DESC
            """,
            memory_id,
            user_id,
            view.all_projects,
            view.project_id,
        )
        return [_revision_from_row(row) for row in rows]

    async def restore_revision(
        self,
        user_id: str,
        memory_id: str,
        revision_id: str,
        view: MemoryView,
        author: MemoryAuthor,
    ) -> SaveMemoryResult:
        """Put a revision's subject and content back. The current text becomes a revision itself."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await _lock_user(conn, user_id)
            current = await _get_for_update(conn, user_id, memory_id, view)
            if current is None:
                raise MemoryNotFoundError(f"No memory with id {memory_id}")
            row = await conn.fetchrow(
                f"""
                SELECT {_REVISION_COLUMNS} FROM memory_revisions r
                WHERE r.id = $1 AND r.memory_id = $2
                """,
                revision_id,
                memory_id,
            )
            if row is None:
                raise MemoryNotFoundError(
                    f"No revision {revision_id} for memory {memory_id}"
                )
            revision = _revision_from_row(row)
            return await _save_locked(
                conn,
                SaveMemoryRequest(
                    user_id=user_id,
                    view=view,
                    location=current.location,
                    kind=current.kind,
                    subject=revision.subject,
                    content=revision.content,
                    author=author,
                    memory_id=memory_id,
                ),
            )


def _search_terms(query: str) -> str:
    """The first distinct words of a query. A save searches with a whole entry's
    text, and the time a search takes grows with every word."""
    words = dict.fromkeys(query.lower().split())
    return " ".join(list(words)[:SEARCH_MAX_TERMS])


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


async def _get_for_update(
    conn: Conn, user_id: str, memory_id: str, view: MemoryView
) -> Memory | None:
    row = await conn.fetchrow(
        f"""
        SELECT {_COLUMNS} FROM memories
        WHERE id = $1 AND user_id = $2 AND {_visible(3, 4)} AND {_LIVE}
        FOR UPDATE
        """,
        memory_id,
        user_id,
        view.all_projects,
        view.project_id,
    )
    return _memory_from_row(row) if row else None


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
        WHERE user_id = $1 AND {_location_matches(2, 3)}
          AND kind = $4 AND lower(subject) = lower($5)
        FOR UPDATE
        """,
        user_id,
        location.scope.value,
        location.project_id,
        kind.value,
        subject,
    )
    return _memory_from_row(row) if row else None


async def _list_in_location(
    conn: Conn,
    user_id: str,
    location: MemoryLocation,
    kind: MemoryKind,
) -> list[Memory]:
    rows = await conn.fetch(
        f"""
        SELECT {_COLUMNS} FROM memories
        WHERE user_id = $1 AND {_location_matches(2, 3)} AND kind = $4
        ORDER BY created_at, id
        """,
        user_id,
        location.scope.value,
        location.project_id,
        kind.value,
    )
    return [_memory_from_row(row) for row in rows]


def _validate(request: SaveMemoryRequest) -> tuple[str, str]:
    subject = request.subject.strip()
    content = request.content.strip()
    if not request.view.allows(request.location):
        raise MemoryValidationError("This chat cannot write to that project's memory")
    if not subject:
        raise MemoryValidationError("Subject must not be empty")
    if len(subject) > SUBJECT_MAX_CHARS:
        raise MemoryValidationError(
            f"Subject is longer than {SUBJECT_MAX_CHARS} characters"
        )
    # Subjects are listed one per line in the always-loaded block.
    if any(
        unicodedata.category(ch)[0] == "C" or ch in "\u2028\u2029" for ch in subject
    ):
        raise MemoryValidationError(
            "Subject must be a single line without control characters"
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
    if request.expires_at is not None:
        if request.clear_expiry:
            raise MemoryValidationError("Set expires_at or clear_expiry, not both")
        if request.expires_at.tzinfo is None:
            raise MemoryValidationError("expires_at must include a time zone")
        if request.expires_at <= datetime.now(request.expires_at.tzinfo):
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


def _core_chars(subject: str, content: str) -> int:
    return len(subject) + len(content)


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
        f"""
        SELECT COUNT(*) FROM memories
        WHERE user_id = $1 AND {_location_matches(2, 3)} AND kind = 'note'
        """,
        request.user_id,
        request.location.scope.value,
        request.location.project_id,
    )
    excess = _required(count) + 1 - limit
    if excess <= 0:
        return []
    if not request.may_evict:
        raise NotesFullError(request.location, limit)
    # Same recency as the always-loaded block, so the note evicted is the one listed last.
    rows = await conn.fetch(
        f"""
        DELETE FROM memories
        WHERE id IN (
            SELECT id FROM memories
            WHERE user_id = $1 AND {_location_matches(2, 3)}
              AND kind = 'note' AND source = ANY($4::text[])
            ORDER BY GREATEST(last_used_at, updated_at), id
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
    return [_memory_from_row(row) for row in rows]


async def _save_locked(conn: Conn, request: SaveMemoryRequest) -> SaveMemoryResult:
    subject, content = _validate(request)
    await _check_project(conn, request.user_id, request.location)
    await conn.execute(
        "DELETE FROM memories WHERE user_id = $1 AND expires_at <= NOW()",
        request.user_id,
    )

    if request.memory_id is not None:
        target = await _get_for_update(
            conn, request.user_id, request.memory_id, request.view
        )
        if target is None:
            raise MemoryNotFoundError(f"No memory with id {request.memory_id}")
    else:
        target = await _find_by_subject(
            conn, request.user_id, request.location, request.kind, subject
        )

    if target is not None and request.create_only:
        raise MemorySubjectConflictError(target)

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
                    id, user_id, scope, project_id, created_by, updated_by, kind, subject,
                    content, source, source_chat_id, expires_at
                )
                VALUES ($1, $2, $3, $4, $5, $5, $6, $7, $8, $9, $10, $11)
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
                memory=_memory_from_row(_required(row)), created=True, evicted=evicted
            )

        if target.subject != subject or target.content != content:
            await _write_revision(conn, target)
        source = (
            MemorySource.USER
            if target.source == MemorySource.USER
            else request.author.source
        )
        expires_at = (
            None if request.clear_expiry else request.expires_at or target.expires_at
        )
        row = await conn.fetchrow(
            f"""
            UPDATE memories SET
                scope = $2, project_id = $3, updated_by = $4, kind = $5, subject = $6,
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
            source.value,
            request.author.chat_id,
            expires_at,
        )
        return SaveMemoryResult(
            memory=_memory_from_row(_required(row)), created=False, evicted=evicted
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
        previous.updated_by,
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
