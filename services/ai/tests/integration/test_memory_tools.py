"""The memory tools against the built-in provider and ParadeDB."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

import db.connection
from db import ChatsRepository, MessagesRepository
from db.memories import MemoriesRepository
from db.models import UserConfiguration
from memory.builtin import PostgresMemoryProvider
from memory.types import MemoryKind, MemoryLocation, MemoryView
from services.chat_memories import open_chat_memory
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


def _entry(subject: str, content: str, kind="note", **extra) -> dict:
    return {
        "subject": subject,
        "content": content,
        "kind": kind,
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
    note = _entry("Launch date", "9 March")
    memory_id = _saved_id(await tools.execute("save_memory", note, inside))

    outside = await _context(db_pool, user_id)
    search = {"query": "launch date"}
    assert "9 March" in _text(await tools.execute("search_memory", search, inside))
    assert "No memory" in _text(await tools.execute("search_memory", search, outside))
    assert (await tools.execute("delete_memory", {"id": memory_id}, outside)).is_error


async def test_a_project_chat_cannot_change_a_general_entry(
    tools, repo, db_pool, user_id
):
    outside = await _context(db_pool, user_id)
    memory_id = _saved_id(
        await tools.execute("save_memory", _entry("Format", "Tables"), outside)
    )
    inside = await _context(db_pool, user_id, await _create_project(db_pool, user_id))
    change = _entry("Format", "Bluefin slides", id=memory_id)
    refused = await tools.execute("save_memory", change, inside)
    assert refused.is_error and "applies everywhere" in _text(refused)
    kept = await repo.get(user_id, memory_id, MemoryView.everything())
    assert kept.content == "Tables" and kept.location == MemoryLocation.user()


async def test_naming_a_project_reads_its_memory_from_outside(tools, db_pool, user_id):
    project_id = await _create_project(db_pool, user_id)
    inside = await _context(db_pool, user_id, project_id)
    note = _entry("Launch date", "9 March")
    _saved_id(await tools.execute("save_memory", note, inside))
    outside = await _context(db_pool, user_id)

    search = {"query": "launch date", "project": f"project {project_id}"}
    found = _text(await tools.execute("search_memory", search, outside))
    assert "9 March" in found and "can't be saved to memory" in found

    stranger = await _context(db_pool, await _create_user(db_pool))
    refused = await tools.execute("search_memory", search, stranger)
    assert refused.is_error and "9 March" not in _text(refused)


async def test_a_chat_that_may_have_read_another_project_cannot_save(
    tools, db_pool, user_id
):
    messages = MessagesRepository(db_pool)

    async def saves(tool: str, tool_input: object, project_id=None) -> bool:
        context = await _context(db_pool, user_id, project_id)
        asked = await messages.create(
            context.chat_id, {"role": "user", "content": "Hello"}
        )
        call = {"type": "tool_use", "id": "t1", "name": tool, "input": tool_input}
        await messages.create(
            context.chat_id, {"role": "assistant", "content": [call]}, asked.id
        )
        entry = _entry(f"Fact {context.chat_id}", "Mira caters")
        result = await tools.execute("save_memory", entry, context)
        assert not result.is_error or "another project" in _text(result)
        return not result.is_error

    assert await saves("delegate", {})
    # The user's only project, deleted after the chat read it.
    assert not await saves("search_chats", {"project": "Deleted since"})
    assert await saves("search_chats", ["not an object"])
    gamma = await _create_project(db_pool, user_id)
    assert await saves("delegate", {}, gamma)
    delta = await _create_project(db_pool, user_id)
    for tool in ("search_chats", "list_chats", "read_chat", "search_memory"):
        assert not await saves(tool, {"project": gamma})
        assert not await saves(tool, {"project": delta}, gamma)
        assert await saves(tool, {"project": gamma}, gamma)
        assert await saves(tool, {"project": ""})
        assert await saves(tool, {})
    assert not await saves("search_chats", {"project": "Renamed since"})
    assert not await saves("delegate", {})
    assert await saves("search", {"query": "caterer"})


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
    # Merging a general entry into a project's would lose it everywhere else.
    project_id = await _create_project(db_pool, user_id)
    inside = await _context(db_pool, user_id, project_id)
    in_project = await tools.execute(
        "save_memory", _entry("Team tea", "Oolong tea"), inside
    )
    assert "similar" not in json.loads(_text(in_project))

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


async def _store_block(chats: ChatsRepository, chat_id: str, block: str) -> None:
    claim = await chats.claim_memory_snapshot(chat_id, None)
    assert claim is not None
    assert await chats.store_memory_snapshot(chat_id, claim, block)


async def test_deleting_clears_the_users_stored_blocks_without_moving_chats(
    tools, db_pool, user_id
):
    chats = ChatsRepository(db_pool)
    context = await _context(db_pool, user_id)
    memory_id = _saved_id(
        await tools.execute("save_memory", _entry("Tea", "Oolong"), context)
    )
    old_chat = await chats.create(user_id)
    await _store_block(chats, old_chat.id, "block")
    stranger = await chats.create(await _create_user(db_pool))
    await _store_block(chats, stranger.id, "theirs")

    result = await tools.execute("delete_memory", {"id": memory_id}, context)
    assert json.loads(_text(result)) == {"status": "deleted", "id": memory_id}
    assert await chats.get_memory_snapshot(old_chat.id) is None
    assert await chats.get_memory_snapshot(stranger.id) == "theirs"

    # A retry after the entry is gone still clears blocks.
    await _store_block(chats, old_chat.id, "block")
    await tools.execute("delete_memory", {"id": memory_id}, context)
    assert await chats.get_memory_snapshot(old_chat.id) is None
    after = await chats.get(old_chat.id)
    assert after is not None and after.updated_at == old_chat.updated_at


async def test_moving_a_chat_to_another_project_drops_its_block(db_pool, user_id):
    chats = ChatsRepository(db_pool)
    chat = await chats.create(user_id)
    await _store_block(chats, chat.id, "block")
    await chats.update_title(chat.id, "Same project")
    assert await chats.get_memory_snapshot(chat.id) == "block"
    await db_pool.execute(
        "UPDATE chats SET project_id = $2 WHERE id = $1",
        chat.id,
        await _create_project(db_pool, user_id),
    )
    assert await chats.get_memory_snapshot(chat.id) is None


class _ChangesWhileRendering(PostgresMemoryProvider):
    """Runs `change` after the block's entries were read and before it is stored."""

    change: Callable[[], Awaitable[object]] | None = None

    async def build_block(self, user_id: str, project_id: str | None) -> str | None:
        block = await super().build_block(user_id, project_id)
        if self.change is not None:
            change, self.change = self.change, None
            await change()
        return block


async def test_an_entry_deleted_while_a_block_is_rendered_is_not_stored(
    repo, db_pool, user_id
):
    provider = _ChangesWhileRendering(repo)
    tools = MemoryToolHandler(provider, ["save_memory"])
    context = await _context(db_pool, user_id)
    saved = await tools.execute(
        "save_memory", _entry("Tea", "Oolong", kind="core"), context
    )
    chat = await ChatsRepository(db_pool).create(user_id)
    provider.change = lambda: provider.delete(
        user_id, _saved_id(saved), MemoryView.chat(None)
    )
    memory = await open_chat_memory(provider, chat.id, user_id, None)
    assert "Oolong" not in memory.block
    stored = await ChatsRepository(db_pool).get_memory_snapshot(chat.id)
    assert stored == memory.block


async def test_a_chat_moved_while_its_block_is_rendered_stores_nothing(
    repo, db_pool, user_id
):
    provider = _ChangesWhileRendering(repo)
    chat = await ChatsRepository(db_pool).create(user_id)
    project_id = await _create_project(db_pool, user_id)
    provider.change = lambda: db_pool.execute(
        "UPDATE chats SET project_id = $2 WHERE id = $1", chat.id, project_id
    )
    await open_chat_memory(provider, chat.id, user_id, None)
    assert await ChatsRepository(db_pool).get_memory_snapshot(chat.id) is None


async def test_expiry_is_shown_in_the_block_and_in_results(tools, db_pool, user_id):
    context = await _context(db_pool, user_id)
    await tools.execute(
        "save_memory",
        _entry("Leave", "Away", kind="core", expires_at="2099-12-31T18:30:00+00:00"),
        context,
    )
    provider = PostgresMemoryProvider(MemoriesRepository(db_pool))
    block = await provider.build_block(user_id, None)
    assert block is not None and "expires 2099-12-31 18:30 UTC" in block
    found = await tools.execute("search_memory", {"query": "leave"}, context)
    assert "expires 2099-12-31 18:30 UTC" in _text(found)


async def test_changing_memory_needs_approval_and_impossible_calls_are_not_asked(
    tools, db_pool, user_id
):
    assert tools.requires_approval("save_memory")
    assert tools.requires_approval("delete_memory")
    assert not tools.requires_approval("search_memory")

    context = await _context(db_pool, user_id)
    entry = _entry("Offsite", "Goa in March")
    assert await tools.input_problem("save_memory", entry, context) is None
    memory_id = _saved_id(await tools.execute("save_memory", entry, context))
    assert (
        await tools.input_problem("delete_memory", {"id": memory_id}, context) is None
    )

    other = await _context(db_pool, await _create_user(db_pool))
    for tool, tool_input in [
        ("delete_memory", {"id": memory_id}),
        ("delete_memory", {}),
        ("save_memory", {**entry, "id": memory_id}),
        ("save_memory", {**entry, "expires_at": "someday"}),
        ("save_memory", {"subject": "Offsite"}),
    ]:
        assert await tools.input_problem(tool, tool_input, other) is not None
