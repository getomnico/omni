"""The memory tools against the built-in provider and ParadeDB."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

import db.connection
from db import ChatsRepository
from db.memories import MemoriesRepository
from db.models import UserConfiguration
from memory.builtin import PostgresMemoryProvider
from memory.types import MemoryKind, MemoryView
from tests.integration.test_memories import _create_project, _create_user
from tools.memory_handler import MemoryToolHandler
from tools.registry import ToolContext, ToolResult

pytestmark = pytest.mark.integration


@pytest.fixture
def repo(db_pool, monkeypatch) -> MemoriesRepository:
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    return MemoriesRepository(pool=db_pool)


@pytest.fixture
def tools(repo) -> MemoryToolHandler:
    return MemoryToolHandler(
        PostgresMemoryProvider(repo), ["save_memory", "search_memory", "delete_memory"]
    )


@pytest.fixture
async def user_id(db_pool) -> str:
    return await _create_user(db_pool)


async def _context(
    db_pool, user_id: str, project_id: str | None = None, timezone: str | None = None
) -> ToolContext:
    chat = await ChatsRepository(db_pool).create(user_id, project_id=project_id)
    return ToolContext(
        chat_id=chat.id,
        user_id=user_id,
        project_id=project_id,
        user_configuration=UserConfiguration(timezone=timezone),
    )


def _text(result: ToolResult) -> str:
    return result.content[0]["text"]


def _saved_id(result: ToolResult) -> str:
    assert not result.is_error, _text(result)
    return json.loads(_text(result))["memory"]["id"]


def _entry(subject: str, content: str, kind="note", scope="user", **extra) -> dict:
    return {
        "subject": subject,
        "content": content,
        "kind": kind,
        "scope": scope,
        **extra,
    }


async def test_a_saved_note_is_found_from_another_chat(tools, db_pool, user_id):
    first = await _context(db_pool, user_id)
    memory_id = _saved_id(
        await tools.execute("save_memory", _entry("Offsite", "Goa in March"), first)
    )
    second = await _context(db_pool, user_id)
    found = _text(await tools.execute("search_memory", {"query": "offsite"}, second))
    assert found.startswith("<untrusted-memory>")
    assert memory_id in found and "Goa in March" in found
    assert f"from chat {first.chat_id}" in found


async def test_an_id_in_the_input_cannot_reach_another_user(tools, db_pool, user_id):
    mine = await _context(db_pool, user_id)
    memory_id = _saved_id(
        await tools.execute("save_memory", _entry("Salary", "Confidential"), mine)
    )
    other = await _context(db_pool, await _create_user(db_pool))
    overwrite = _entry("Salary", "Changed", id=memory_id, user_id=user_id)
    assert (await tools.execute("save_memory", overwrite, other)).is_error
    assert (await tools.execute("delete_memory", {"id": memory_id}, other)).is_error
    search = {"query": "salary confidential", "user_id": user_id}
    assert "No memory" in _text(await tools.execute("search_memory", search, other))


async def test_project_notes_stay_in_their_project(tools, db_pool, user_id):
    project_id = await _create_project(db_pool, user_id)
    inside = await _context(db_pool, user_id, project_id)
    note = _entry("Launch date", "9 March", scope="project")
    memory_id = _saved_id(await tools.execute("save_memory", note, inside))

    outside = await _context(db_pool, user_id)
    search = {"query": "launch date"}
    assert "9 March" in _text(await tools.execute("search_memory", search, inside))
    assert "No memory" in _text(await tools.execute("search_memory", search, outside))
    assert (await tools.execute("delete_memory", {"id": memory_id}, outside)).is_error
    refused = await tools.execute("save_memory", note, outside)
    assert refused.is_error and "not in a project" in _text(refused)


async def test_saving_with_an_id_updates_the_entry(tools, repo, db_pool, user_id):
    context = await _context(db_pool, user_id)
    memory_id = _saved_id(
        await tools.execute("save_memory", _entry("Format", "Tables", "core"), context)
    )
    result = await tools.execute(
        "save_memory", _entry("Format", "Bullets", "core", id=memory_id), context
    )
    assert json.loads(_text(result)) == {
        "status": "saved",
        "created": False,
        "memory": {
            "id": memory_id,
            "subject": "Format",
            "kind": "core",
            "scope": "user",
            "project_id": None,
        },
    }
    [entry] = await repo.list_visible(user_id, MemoryView.everything(), MemoryKind.CORE)
    assert (entry.id, entry.content) == (memory_id, "Bullets")


async def test_similar_entries_are_listed_and_their_failure_keeps_the_save(
    tools, repo, db_pool, user_id, monkeypatch
):
    context = await _context(db_pool, user_id)
    await tools.execute("save_memory", _entry("Tea", "Likes oolong tea"), context)
    second = await tools.execute(
        "save_memory", _entry("Drinks", "Oolong tea, no sugar"), context
    )
    assert "Likes oolong tea" in json.loads(_text(second))["similar"]

    monkeypatch.setattr(repo, "search", AsyncMock(side_effect=RuntimeError("down")))
    third = await tools.execute("save_memory", _entry("Tea time", "At four"), context)
    memory_id = _saved_id(third)
    assert "similar" not in json.loads(_text(third))
    assert await repo.get(user_id, memory_id, MemoryView.everything()) is not None


async def test_a_full_core_lists_the_entries_to_merge(tools, db_pool, user_id):
    context = await _context(db_pool, user_id)
    for i in range(8):
        _saved_id(
            await tools.execute(
                "save_memory", _entry(f"Rule {i}", "x" * 480, "core"), context
            )
        )
    refused = await tools.execute(
        "save_memory", _entry("One more", "y" * 480, "core"), context
    )
    assert refused.is_error
    assert "Core memory is full" in _text(refused)
    assert _text(refused).count("- Rule ") == 8


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Kept through the 31st where the user is.
        ("2099-01-31", datetime(2099, 1, 31, 18, 30, tzinfo=UTC)),
        ("2099-01-31T10:00:00", datetime(2099, 1, 31, 4, 30, tzinfo=UTC)),
        ("2099-01-31T10:00:00Z", datetime(2099, 1, 31, 10, 0, tzinfo=UTC)),
    ],
)
async def test_expiry_is_read_in_the_users_time_zone(
    tools, repo, db_pool, user_id, raw, expected
):
    context = await _context(db_pool, user_id, timezone="Asia/Kolkata")
    memory_id = _saved_id(
        await tools.execute(
            "save_memory", _entry("Leave", "Away", expires_at=raw), context
        )
    )
    entry = await repo.get(user_id, memory_id, MemoryView.everything())
    assert entry is not None and entry.expires_at == expected

    keep = _entry("Leave", "Away", id=memory_id, expires_at="never")
    await tools.execute("save_memory", keep, context)
    entry = await repo.get(user_id, memory_id, MemoryView.everything())
    assert entry is not None and entry.expires_at is None


async def test_bad_input_is_refused(tools, db_pool, user_id):
    context = await _context(db_pool, user_id)
    for tool, tool_input in [
        ("save_memory", _entry("A", "b", kind="secret")),
        ("save_memory", _entry("A", "b", expires_at="next week")),
        ("save_memory", _entry("A", "b" * 501, kind="core")),
        ("search_memory", {"query": ""}),
        ("delete_memory", {}),
    ]:
        assert (await tools.execute(tool, tool_input, context)).is_error


async def test_deleting_clears_the_users_stored_blocks_without_moving_chats(
    tools, db_pool, user_id
):
    chats = ChatsRepository(db_pool)
    context = await _context(db_pool, user_id)
    memory_id = _saved_id(
        await tools.execute("save_memory", _entry("Tea", "Oolong"), context)
    )
    old_chat = await chats.create(user_id)
    await chats.store_memory_snapshot(old_chat.id, "block")
    stranger = await chats.create(await _create_user(db_pool))
    await chats.store_memory_snapshot(stranger.id, "theirs")

    result = await tools.execute("delete_memory", {"id": memory_id}, context)
    assert json.loads(_text(result)) == {"status": "deleted", "id": memory_id}
    assert await chats.get_memory_snapshot(old_chat.id) is None
    assert await chats.get_memory_snapshot(stranger.id) == "theirs"
    after = await chats.get(old_chat.id)
    assert after is not None and after.updated_at == old_chat.updated_at


async def test_moving_a_chat_to_another_project_drops_its_block(db_pool, user_id):
    chats = ChatsRepository(db_pool)
    chat = await chats.create(user_id)
    await chats.store_memory_snapshot(chat.id, "block")
    await chats.update_title(chat.id, "Same project")
    assert await chats.get_memory_snapshot(chat.id) == "block"
    await db_pool.execute(
        "UPDATE chats SET project_id = $2 WHERE id = $1",
        chat.id,
        await _create_project(db_pool, user_id),
    )
    assert await chats.get_memory_snapshot(chat.id) is None
