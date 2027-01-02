"""The memory block is built once per chat and sent unchanged on every turn."""

from __future__ import annotations

import json

import pytest
from ulid import ULID

from db import ChatsRepository, MessagesRepository
from db.memories import MemoriesRepository
from db.tool_approvals import ToolApprovalsRepository, ToolApprovalStatus
from memory import MemoryMode, resolve_memory_mode
from memory.builtin import PostgresMemoryProvider
from memory.types import (
    MemoryAuthor,
    MemoryKind,
    MemoryLocation,
    MemorySource,
    MemoryView,
    SaveMemoryRequest,
)
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client

pytestmark = pytest.mark.integration


class _RecordingProvider(PostgresMemoryProvider):
    def __init__(self, pool) -> None:
        super().__init__(MemoriesRepository(pool))
        self.finished: list[tuple[str, str, str | None]] = []

    async def on_chat_finished(self, user_id, chat_id, project_id) -> None:
        self.finished.append((user_id, chat_id, project_id))
        raise RuntimeError("a failing hook must not fail the turn")


@pytest.fixture(autouse=True)
def memory_on(monkeypatch):
    monkeypatch.setattr("routers.chat.resolve_memory_mode", lambda *_: MemoryMode.ON)


async def _remember(
    provider: PostgresMemoryProvider,
    user_id: str,
    subject: str,
    source: MemorySource = MemorySource.ASSISTANT,
):
    await provider.save(
        SaveMemoryRequest(
            user_id=user_id,
            view=MemoryView.chat(None),
            location=MemoryLocation.user(),
            kind=MemoryKind.CORE,
            subject=subject,
            content=f"{subject} body",
            author=MemoryAuthor(user_id=user_id, source=source),
        )
    )


def _memory_texts(call: dict) -> list[str]:
    return [
        block["text"]
        for message in call["messages"]
        if not isinstance(message["content"], str)
        for block in message["content"]
        if block["type"] == "text" and block["text"].startswith("<untrusted-memory>")
    ]


async def _turn(app, llm, chat_id: str, question: str | None = None) -> list:
    repo = MessagesRepository()
    if question is not None:
        parent = (await repo.get_active_path(chat_id))[-1]
        await repo.create(
            chat_id, {"role": "user", "content": question}, parent_id=parent.id
        )
    llm.responses = [("text", "An answer.")]
    async with _client(app) as client:
        return await collect_sse_events(client, chat_id)


@pytest.fixture
def chat_app(seeded_chat, redis_client, redis_keys, db_pool):
    _, _, model_id = seeded_chat
    llm = GatedRecordingLLM([("text", "An answer.")], model_id)
    app = _build_chat_app(llm, redis_client, model_id)
    app.state.memory_provider = _RecordingProvider(db_pool)
    return app, llm


async def test_the_block_is_reused_until_memory_is_edited(seeded_chat, chat_app):
    chat_id, user_id, _ = seeded_chat
    app, llm = chat_app
    provider = app.state.memory_provider
    await _remember(provider, user_id, "Tea")

    await _turn(app, llm, chat_id)
    await _remember(provider, user_id, "Coffee")
    await _turn(app, llm, chat_id, "Next")
    first, second = llm.calls[0], llm.calls[-1]
    [block] = _memory_texts(first)
    assert "Tea body" in block
    assert _memory_texts(second) == [block]
    assert second["system_prompt"] == first["system_prompt"]
    assert second["messages"][: len(first["messages"])] == first["messages"]

    await _remember(provider, user_id, "Water", source=MemorySource.USER)
    await _turn(app, llm, chat_id, "And now")
    [rebuilt] = _memory_texts(llm.calls[-1])
    assert "Coffee body" in rebuilt and "Water body" in rebuilt

    stored = await MessagesRepository().get_active_path(chat_id)
    assert not any("untrusted-memory" in str(row.message) for row in stored)


async def test_a_chat_that_started_with_empty_memory_keeps_its_prompt(
    seeded_chat, chat_app
):
    chat_id, user_id, _ = seeded_chat
    app, llm = chat_app
    await _turn(app, llm, chat_id)
    await _remember(app.state.memory_provider, user_id, "Tea")
    await _turn(app, llm, chat_id, "Next")
    [first], [second] = _memory_texts(llm.calls[0]), _memory_texts(llm.calls[-1])
    assert "Nothing is saved yet" in first
    assert second == first


async def test_the_provider_hears_about_finished_turns(seeded_chat, chat_app):
    chat_id, user_id, _ = seeded_chat
    app, llm = chat_app
    events = await _turn(app, llm, chat_id)
    assert app.state.memory_provider.finished == [(user_id, chat_id, None)]
    assert "Stream ended" in str(events)


async def test_memory_off_means_no_block_no_tools_and_no_hook(
    seeded_chat, chat_app, monkeypatch
):
    chat_id, _, _ = seeded_chat
    app, llm = chat_app
    monkeypatch.setattr("routers.chat.resolve_memory_mode", lambda *_: MemoryMode.OFF)
    await _turn(app, llm, chat_id)
    call = llm.calls[0]
    assert _memory_texts(call) == []
    assert "save_memory" not in str(call["tools"])
    assert "# Memory" not in call["system_prompt"]
    assert app.state.memory_provider.finished == []
    assert await ChatsRepository().get_memory_snapshot(chat_id) is None


@pytest.mark.parametrize(
    ("org", "user", "offered"),
    [("chat", None, True), ("off", "chat", False), ("chat", "off", False)],
)
async def test_the_org_and_user_settings_decide(
    seeded_chat, chat_app, monkeypatch, db_pool, org, user, offered
):
    chat_id, user_id, _ = seeded_chat
    app, llm = chat_app
    monkeypatch.setattr("routers.chat.resolve_memory_mode", resolve_memory_mode)
    set_org = """UPDATE configuration SET value = jsonb_build_object('value', $1::text)
                 WHERE scope = 'global' AND key = 'memory_mode_default'"""
    if user is not None:
        await db_pool.execute(
            """INSERT INTO configuration (scope, user_id, key, value)
               VALUES ('user', $1, 'memory_mode', jsonb_build_object('value', $2::text))""",
            user_id,
            user,
        )
    await db_pool.execute(set_org, org)
    try:
        await _turn(app, llm, chat_id)
    finally:
        await db_pool.execute(set_org, "on")
    assert ("save_memory" in str(llm.calls[0]["tools"])) is offered


async def test_a_project_chat_saves_to_its_project(seeded_chat, chat_app, db_pool):
    chat_id, user_id, _ = seeded_chat
    app, llm = chat_app
    project_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Launch')",
        project_id,
        user_id,
    )
    await db_pool.execute(
        "UPDATE chats SET project_id = $2 WHERE id = $1", chat_id, project_id
    )
    entry = {
        "subject": "Codename",
        "content": "Bluefin",
        "kind": "note",
    }
    save = {"name": "save_memory", "input": entry, "id": "toolu_save"}
    llm.responses = [("tool_call", save), ("text", "Saved.")]
    location = MemoryLocation.project(project_id)
    provider = app.state.memory_provider
    async with _client(app) as client:
        events = await collect_sse_events(client, chat_id)
        [asked] = [
            json.loads(data) for kind, data, _ in events if kind == "approval_required"
        ]
        assert await provider.list_entries(user_id, location) == []

        await ToolApprovalsRepository().update_status(
            asked["approval_id"], ToolApprovalStatus.APPROVED, user_id
        )
        await collect_sse_events(client, chat_id)
    saved = await provider.list_entries(user_id, location)
    assert [m.subject for m in saved] == ["Codename"]


async def _review_waits(db_pool, chat_id: str) -> bool:
    return await db_pool.fetchval(
        "SELECT EXISTS (SELECT 1 FROM chat_memory_reviews WHERE chat_id = $1)", chat_id
    )


async def test_a_turn_queues_a_review_and_a_turn_without_memory_drops_it(
    seeded_chat, chat_app, db_pool, monkeypatch
):
    chat_id, _, _ = seeded_chat
    app, llm = chat_app
    await _turn(app, llm, chat_id)
    assert await _review_waits(db_pool, chat_id)
    monkeypatch.setattr("routers.chat.resolve_memory_mode", lambda *_: MemoryMode.OFF)
    await _turn(app, llm, chat_id, "Off the record")
    assert not await _review_waits(db_pool, chat_id)
