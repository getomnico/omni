"""Integration tests for the built-in memory repository and provider against ParadeDB."""

from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from db import ChatsRepository, UsersRepository
from db.memories import MemoriesRepository
from memory.builtin import PostgresMemoryProvider
from memory.types import (
    CORE_MAX_ENTRIES,
    PROJECT_NOTES_MAX,
    REVISIONS_KEPT,
    CoreMemoryFullError,
    MemoryAuthor,
    MemoryKind,
    MemoryLocation,
    MemoryNotFoundError,
    MemorySource,
    MemorySubjectConflictError,
    MemoryValidationError,
    MemoryView,
    NotesFullError,
    SaveMemoryRequest,
)

pytestmark = pytest.mark.integration

ALL = MemoryView.everything()


async def _create_user(db_pool) -> str:
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Memory User",
    )
    return user.id


async def _create_project(db_pool, user_id: str) -> str:
    project_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, $3)",
        project_id,
        user_id,
        f"Project {project_id}",
    )
    return project_id


@pytest.fixture
async def user_id(db_pool) -> str:
    return await _create_user(db_pool)


@pytest.fixture
def repo(db_pool) -> MemoriesRepository:
    return MemoriesRepository(pool=db_pool)


@pytest.fixture
def provider(repo) -> PostgresMemoryProvider:
    return PostgresMemoryProvider(repo)


def _request(
    user_id: str,
    subject: str,
    content: str,
    kind: MemoryKind = MemoryKind.NOTE,
    location: MemoryLocation | None = None,
    source: MemorySource = MemorySource.ASSISTANT,
    memory_id: str | None = None,
    expires_at: datetime | None = None,
    chat_id: str | None = None,
    view: MemoryView | None = None,
    clear_expiry: bool = False,
) -> SaveMemoryRequest:
    return SaveMemoryRequest(
        user_id=user_id,
        view=view or MemoryView.everything(),
        location=location or MemoryLocation.user(),
        kind=kind,
        subject=subject,
        content=content,
        author=MemoryAuthor(user_id=user_id, source=source, chat_id=chat_id),
        memory_id=memory_id,
        expires_at=expires_at,
        clear_expiry=clear_expiry,
    )


async def _bulk_insert_notes(
    db_pool, user_id: str, location: MemoryLocation, count: int, source: MemorySource
) -> list[str]:
    ids = [str(ULID()) for _ in range(count)]
    await db_pool.executemany(
        """
        INSERT INTO memories (id, user_id, scope, project_id, created_by, kind, subject, content, source)
        VALUES ($1, $2, $3, $4, $2, 'note', $5, 'filler', $6)
        """,
        [
            (
                mid,
                user_id,
                location.scope.value,
                location.project_id,
                f"filler {mid}",
                source.value,
            )
            for mid in ids
        ],
    )
    return ids


async def test_search_ranks_by_relevance_and_stems(repo, user_id):
    strong = await repo.save(
        _request(user_id, "Release process", "Releases are cut on Tuesdays from master")
    )
    weak = await repo.save(
        _request(user_id, "Writing style", "Short sentences, even in release notes")
    )
    await repo.save(_request(user_id, "Coffee", "Takes it black"))

    hits = await repo.search(user_id, "release", ALL, limit=10)
    assert [h.memory.id for h in hits] == [strong.memory.id, weak.memory.id]
    assert hits[0].score > hits[1].score

    stemmed = await repo.search(user_id, "released", ALL, limit=10)
    assert strong.memory.id in {h.memory.id for h in stemmed}

    core_only = await repo.search(
        user_id, "release", ALL, limit=10, kind=MemoryKind.CORE
    )
    assert core_only == []


async def test_search_works_with_a_generic_plan(db_pool, user_id):
    # Postgres may switch a prepared query to a generic plan after a few runs, and
    # ParadeDB rejects some query shapes only then.
    project_id = await _create_project(db_pool, user_id)
    async with db_pool.acquire() as conn:
        generic = MemoriesRepository(pool=conn)
        in_project = MemoryLocation.project(project_id)
        note = _request(user_id, "Wombat", "Digs burrows", location=in_project)
        saved = (await MemoriesRepository(pool=db_pool).save(note)).memory
        await conn.execute("SET plan_cache_mode = force_generic_plan")
        for view, found in (
            (ALL, [saved.id]),
            (MemoryView.chat(project_id), [saved.id]),
            (MemoryView.chat(None), []),
        ):
            for kind in (None, MemoryKind.NOTE):
                hits = await generic.search(user_id, "wombat", view, 5, kind)
                assert [h.memory.id for h in hits] == found
                assert not await generic.search(
                    user_id, "wombat", view, 5, kind, exclude_id=saved.id
                )


async def test_search_respects_owner_and_project_scope(db_pool, repo, user_id):
    project_a = await _create_project(db_pool, user_id)
    project_b = await _create_project(db_pool, user_id)
    other_user = await _create_user(db_pool)

    own = await repo.save(_request(user_id, "Zebra user", "zebra fact for the user"))
    in_a = await repo.save(
        _request(
            user_id,
            "Zebra A",
            "zebra fact for A",
            location=MemoryLocation.project(project_a),
        )
    )
    in_b = await repo.save(
        _request(
            user_id,
            "Zebra B",
            "zebra fact for B",
            location=MemoryLocation.project(project_b),
        )
    )
    await repo.save(_request(other_user, "Zebra other", "zebra fact for someone else"))

    async def ids(project_id: str | None) -> set[str]:
        return {
            h.memory.id
            for h in await repo.search(
                user_id, "zebra", MemoryView.chat(project_id), limit=20
            )
        }

    assert await ids(None) == {own.memory.id}
    assert await ids(project_a) == {own.memory.id, in_a.memory.id}
    assert await ids(project_b) == {own.memory.id, in_b.memory.id}

    other_hits = await repo.search(
        other_user, "zebra", MemoryView.chat(project_a), limit=20
    )
    assert [h.memory.subject for h in other_hits] == ["Zebra other"]


async def test_project_scope_requires_an_owned_project(db_pool, repo, user_id):
    other_user = await _create_user(db_pool)
    foreign_project = await _create_project(db_pool, other_user)

    with pytest.raises(MemoryValidationError):
        await repo.save(
            _request(
                user_id, "Sneaky", "x", location=MemoryLocation.project(foreign_project)
            )
        )


async def test_upsert_on_subject_replaces_and_keeps_a_revision(db_pool, repo, user_id):
    chat = await ChatsRepository(pool=db_pool).create(user_id, title="Prefs")
    first = await repo.save(_request(user_id, "Tone", "Formal", kind=MemoryKind.CORE))
    second = await repo.save(
        _request(
            user_id,
            "  TONE ",
            "Casual",
            kind=MemoryKind.CORE,
            source=MemorySource.USER,
            chat_id=chat.id,
        )
    )

    assert first.created is True
    assert second.created is False
    assert second.memory.id == first.memory.id
    assert second.memory.subject == "TONE"
    assert second.memory.content == "Casual"
    assert second.memory.source == MemorySource.USER
    assert second.memory.source_chat_id == chat.id

    revisions = await repo.list_revisions(user_id, first.memory.id, ALL)
    assert len(revisions) == 1
    assert (revisions[0].subject, revisions[0].content) == ("Tone", "Formal")
    assert revisions[0].source == MemorySource.ASSISTANT
    assert revisions[0].written_at == first.memory.updated_at

    # Same subject in the other kind is a separate entry.
    note = await repo.save(_request(user_id, "Tone", "Background on tone"))
    assert note.created is True

    # An unchanged write leaves no revision.
    await repo.save(_request(user_id, "TONE", "Casual", kind=MemoryKind.CORE))
    assert len(await repo.list_revisions(user_id, first.memory.id, ALL)) == 1


async def test_replace_by_id_checks_owner_and_subject_clash(db_pool, repo, user_id):
    a = await repo.save(_request(user_id, "Alpha", "a"))
    b = await repo.save(_request(user_id, "Beta", "b"))

    with pytest.raises(MemorySubjectConflictError):
        await repo.save(_request(user_id, "alpha", "renamed", memory_id=b.memory.id))

    other_user = await _create_user(db_pool)
    with pytest.raises(MemoryNotFoundError):
        await repo.save(_request(other_user, "Gamma", "stolen", memory_id=a.memory.id))
    assert await repo.get(other_user, a.memory.id, ALL) is None
    assert await repo.delete(other_user, a.memory.id, ALL) is False

    renamed = await repo.save(_request(user_id, "Alpha 2", "a2", memory_id=a.memory.id))
    assert renamed.memory.id == a.memory.id
    assert renamed.memory.subject == "Alpha 2"


async def test_revisions_are_trimmed_and_restorable(repo, user_id):
    saved = await repo.save(_request(user_id, "Counter", "v0"))
    for i in range(1, REVISIONS_KEPT + 3):
        await repo.save(_request(user_id, "Counter", f"v{i}"))

    revisions = await repo.list_revisions(user_id, saved.memory.id, ALL)
    assert len(revisions) == REVISIONS_KEPT
    assert revisions[0].content == f"v{REVISIONS_KEPT + 1}"
    assert revisions[-1].content == "v2"

    oldest = revisions[-1]
    restored = await repo.restore_revision(
        user_id,
        saved.memory.id,
        oldest.id,
        ALL,
        MemoryAuthor(user_id, MemorySource.USER),
    )
    assert restored.memory.content == "v2"
    assert restored.memory.source == MemorySource.USER

    after = await repo.list_revisions(user_id, saved.memory.id, ALL)
    assert len(after) == REVISIONS_KEPT
    assert after[0].content == f"v{REVISIONS_KEPT + 2}"

    with pytest.raises(MemoryNotFoundError):
        await repo.restore_revision(
            user_id,
            saved.memory.id,
            str(ULID()),
            ALL,
            MemoryAuthor(user_id, MemorySource.USER),
        )


async def test_deleting_an_entry_deletes_its_revisions(db_pool, repo, user_id):
    saved = await repo.save(_request(user_id, "Short-lived", "one"))
    await repo.save(_request(user_id, "Short-lived", "two"))
    assert await repo.delete(user_id, saved.memory.id, ALL) is True
    count = await db_pool.fetchval(
        "SELECT COUNT(*) FROM memory_revisions WHERE memory_id = $1", saved.memory.id
    )
    assert count == 0


async def test_core_cap_by_entries(repo, user_id):
    for i in range(CORE_MAX_ENTRIES):
        await repo.save(_request(user_id, f"Core {i}", "x", kind=MemoryKind.CORE))

    with pytest.raises(CoreMemoryFullError) as exc:
        await repo.save(_request(user_id, "One too many", "x", kind=MemoryKind.CORE))
    assert len(exc.value.core_entries) == CORE_MAX_ENTRIES

    # Replacing an existing entry still fits.
    replaced = await repo.save(_request(user_id, "Core 0", "y", kind=MemoryKind.CORE))
    assert replaced.created is False


async def test_core_cap_by_characters_and_entry_length(db_pool, repo, user_id):
    # Subject and content both count: 8 entries of 496 characters fill 3,968 of 4,000.
    for i in range(8):
        await repo.save(_request(user_id, f"Core {i}", "c" * 490, kind=MemoryKind.CORE))

    with pytest.raises(CoreMemoryFullError):
        await repo.save(_request(user_id, "Core 8", "c" * 490, kind=MemoryKind.CORE))

    with pytest.raises(MemoryValidationError):
        await repo.save(_request(user_id, "Too long", "c" * 501, kind=MemoryKind.CORE))

    # Each location has its own core budget.
    project_id = await _create_project(db_pool, user_id)
    in_project = await repo.save(
        _request(
            user_id,
            "Core 8",
            "c" * 490,
            kind=MemoryKind.CORE,
            location=MemoryLocation.project(project_id),
        )
    )
    assert in_project.created is True


async def test_notes_cap_evicts_least_recently_used_assistant_note(
    db_pool, repo, user_id
):
    project_id = await _create_project(db_pool, user_id)
    location = MemoryLocation.project(project_id)
    await _bulk_insert_notes(
        db_pool, user_id, location, PROJECT_NOTES_MAX - 2, MemorySource.USER
    )
    stale, fresh = await _bulk_insert_notes(
        db_pool, user_id, location, 2, MemorySource.ASSISTANT
    )
    await repo.mark_used(user_id, [fresh])

    result = await repo.save(_request(user_id, "New note", "n", location=location))
    assert [m.id for m in result.evicted] == [stale]
    assert await repo.get(user_id, stale, ALL) is None
    assert await repo.get(user_id, fresh, ALL) is not None

    # Replacing a note in place needs no room.
    replaced = await repo.save(_request(user_id, "New note", "n2", location=location))
    assert replaced.evicted == []

    second = await repo.save(_request(user_id, "Another", "a", location=location))
    assert [m.id for m in second.evicted] == [fresh]


async def test_notes_cap_refuses_when_only_user_notes_remain(db_pool, repo, user_id):
    project_id = await _create_project(db_pool, user_id)
    location = MemoryLocation.project(project_id)
    await _bulk_insert_notes(
        db_pool, user_id, location, PROJECT_NOTES_MAX, MemorySource.USER
    )

    with pytest.raises(NotesFullError):
        await repo.save(_request(user_id, "No room", "x", location=location))

    count = await db_pool.fetchval(
        "SELECT COUNT(*) FROM memories WHERE project_id = $1", project_id
    )
    assert count == PROJECT_NOTES_MAX

    # The user's own memory has a separate cap.
    elsewhere = await repo.save(_request(user_id, "No room", "x"))
    assert elsewhere.created is True


async def test_expired_entries_are_hidden_and_swept(db_pool, repo, user_id):
    kept = await repo.save(
        _request(
            user_id,
            "Trip",
            "quokka visit next week",
            expires_at=datetime.now(UTC) + timedelta(days=7),
        )
    )
    expired = await repo.save(_request(user_id, "Old trip", "quokka visit last year"))
    await db_pool.execute(
        "UPDATE memories SET expires_at = NOW() - INTERVAL '1 minute' WHERE id = $1",
        expired.memory.id,
    )

    assert {
        h.memory.id for h in await repo.search(user_id, "quokka", ALL, limit=10)
    } == {kept.memory.id}
    assert await repo.get(user_id, expired.memory.id, ALL) is None
    listed = await repo.list_entries(user_id, None, None, limit=50, offset=0)
    assert expired.memory.id not in {m.id for m in listed}

    with pytest.raises(MemoryValidationError):
        await repo.save(
            _request(
                user_id,
                "Past",
                "x",
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )

    swept = await repo.delete_expired()
    assert swept >= 1
    remaining = await db_pool.fetchval(
        "SELECT COUNT(*) FROM memories WHERE id = $1", expired.memory.id
    )
    assert remaining == 0


async def test_saving_a_subject_held_by_an_expired_entry_creates_a_new_one(
    db_pool, repo, user_id
):
    old = await repo.save(_request(user_id, "Status", "on leave"))
    await db_pool.execute(
        "UPDATE memories SET expires_at = NOW() - INTERVAL '1 minute' WHERE id = $1",
        old.memory.id,
    )
    new = await repo.save(_request(user_id, "Status", "back at work"))
    assert new.created is True
    assert new.memory.id != old.memory.id


async def test_provider_search_marks_used_and_save_lists_similar(
    provider, repo, user_id
):
    a = await provider.save(
        _request(user_id, "Deploy target", "We deploy omni to Hetzner")
    )
    assert a.similar == []
    b = await provider.save(
        _request(user_id, "Deploy cadence", "We deploy omni every Friday")
    )
    assert [m.id for m in b.similar] == [a.memory.id]

    hits = await provider.search(user_id, MemoryView.chat(None), "hetzner")
    assert [h.memory.id for h in hits] == [a.memory.id]
    used = await repo.get(user_id, a.memory.id, ALL)
    assert used is not None and used.last_used_at is not None
    assert used.updated_at == a.memory.updated_at


async def test_provider_builds_block_for_scope(db_pool, provider, user_id):
    assert await provider.build_block(user_id, None) is None

    project_id = await _create_project(db_pool, user_id)
    other_project = await _create_project(db_pool, user_id)
    role = await provider.save(
        _request(user_id, "Role", "Founder; writes Rust", kind=MemoryKind.CORE)
    )
    await provider.save(
        _request(
            user_id,
            "Branch rule",
            "Never push to master",
            kind=MemoryKind.CORE,
            location=MemoryLocation.project(project_id),
        )
    )
    await provider.save(_request(user_id, "Holiday plans", "Goa in March"))
    await provider.save(
        _request(user_id, "Hidden", "x", location=MemoryLocation.project(other_project))
    )

    block = await provider.build_block(user_id, project_id)
    assert block is not None
    assert f"- Role [id {role.memory.id}]: Founder; writes Rust" in block
    assert "Always remembered for this project:" in block
    assert "Never push to master" in block
    assert "- Holiday plans" in block
    assert "Goa in March" not in block
    assert "Hidden" not in block
    assert "search_memory" in block

    outside = await provider.build_block(user_id, None)
    assert outside is not None
    assert "Never push to master" not in outside


async def test_delete_all_by_location(db_pool, provider, user_id):
    project_id = await _create_project(db_pool, user_id)
    await provider.save(_request(user_id, "Mine", "x"))
    await provider.save(
        _request(user_id, "Project", "y", location=MemoryLocation.project(project_id))
    )

    assert await provider.delete_all(user_id, MemoryLocation.project(project_id)) == 1
    remaining = await provider.list_entries(user_id)
    assert [m.subject for m in remaining] == ["Mine"]
    assert await provider.delete_all(user_id, None) == 1


async def test_chat_view_limits_operations_by_id(db_pool, provider, user_id):
    project_a = await _create_project(db_pool, user_id)
    project_b = await _create_project(db_pool, user_id)
    in_b = await provider.save(
        _request(user_id, "B secret", "x", location=MemoryLocation.project(project_b))
    )
    from_a = MemoryView.chat(project_a)

    assert await provider.get(user_id, in_b.memory.id, from_a) is None
    assert await provider.list_revisions(user_id, in_b.memory.id, from_a) == []
    assert (
        await provider.delete(user_id, in_b.memory.id, MemoryView.chat(None)) is False
    )
    with pytest.raises(MemoryNotFoundError):
        await provider.save(
            _request(
                user_id,
                "B secret",
                "overwritten",
                location=MemoryLocation.project(project_a),
                memory_id=in_b.memory.id,
                view=from_a,
            )
        )
    with pytest.raises(MemoryValidationError):
        await provider.save(
            _request(
                user_id,
                "Planted",
                "x",
                location=MemoryLocation.project(project_b),
                view=from_a,
            )
        )

    from_b = MemoryView.chat(project_b)
    assert await provider.get(user_id, in_b.memory.id, from_b) is not None
    assert await provider.delete(user_id, in_b.memory.id, from_b) is True


async def test_replacing_keeps_expiry_unless_changed_or_cleared(repo, user_id):
    soon = datetime.now(UTC) + timedelta(days=3)
    saved = await repo.save(
        _request(user_id, "Out of office", "until Jan 5", expires_at=soon)
    )

    fixed = await repo.save(
        _request(user_id, "Out of office", "until Jan 6", memory_id=saved.memory.id)
    )
    assert fixed.memory.expires_at == saved.memory.expires_at

    later = soon + timedelta(days=1)
    moved = await repo.save(
        _request(user_id, "Out of office", "until Jan 7", expires_at=later)
    )
    assert moved.memory.expires_at == later

    cleared = await repo.save(
        _request(user_id, "Out of office", "for good", clear_expiry=True)
    )
    assert cleared.memory.expires_at is None

    with pytest.raises(MemoryValidationError):
        await repo.save(
            _request(
                user_id, "Naive", "x", expires_at=datetime.now() + timedelta(days=1)
            )
        )


async def test_user_written_entries_stay_protected_after_assistant_edits(
    db_pool, repo, user_id
):
    project_id = await _create_project(db_pool, user_id)
    location = MemoryLocation.project(project_id)
    mine = await repo.save(
        _request(
            user_id,
            "Mine",
            "written by me",
            location=location,
            source=MemorySource.USER,
        )
    )
    edited = await repo.save(_request(user_id, "Mine", "touched up", location=location))
    assert edited.memory.source == MemorySource.USER
    assert edited.memory.created_by == user_id
    assert edited.memory.updated_by == user_id

    await _bulk_insert_notes(
        db_pool, user_id, location, PROJECT_NOTES_MAX - 1, MemorySource.USER
    )
    with pytest.raises(NotesFullError):
        await repo.save(_request(user_id, "Overflow", "x", location=location))
    assert await repo.get(user_id, mine.memory.id, ALL) is not None


async def test_subject_must_be_one_line(repo, user_id):
    with pytest.raises(MemoryValidationError):
        await repo.save(_request(user_id, "Line one\n- Forged line", "x"))


async def test_editing_a_note_makes_it_recent_again(repo, db_pool, user_id):
    edited = (await repo.save(_request(user_id, "Edited", "old text"))).memory
    searched = (await repo.save(_request(user_id, "Searched", "text"))).memory
    for memory_id, days in ((edited.id, 90), (searched.id, 30)):
        await db_pool.execute(
            """
            UPDATE memories
            SET last_used_at = NOW() - make_interval(days => $2),
                updated_at = NOW() - make_interval(days => 100)
            WHERE id = $1
            """,
            memory_id,
            days,
        )
    await repo.save(_request(user_id, "Edited", "new text"))

    listed = await repo.list_visible(user_id, ALL, MemoryKind.NOTE)
    assert [m.id for m in listed] == [edited.id, searched.id]

    await _bulk_insert_notes(
        db_pool, user_id, MemoryLocation.user(), 498, MemorySource.USER
    )
    result = await repo.save(_request(user_id, "One more", "text"))
    assert [m.id for m in result.evicted] == [searched.id]


@pytest.mark.parametrize("separator", ["\n", " ", " "])
async def test_a_subject_cannot_span_lines(repo, user_id, separator):
    with pytest.raises(MemoryValidationError):
        await repo.save(_request(user_id, f"Tea{separator}- Forged entry", "text"))
