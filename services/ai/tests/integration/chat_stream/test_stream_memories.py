"""Memories travel on user messages, so the system prompt and earlier messages
stay the same from turn to turn."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import pytest

from db import MessagesRepository
from db.models import ChatMessage
from memory import MemoryMode, MemoryProvider, MemoryRecord, MemorySearchHit
from services.chat_memories import recall_memories
from tests.helpers import GatedRecordingLLM, collect_sse_events, user_text
from tests.integration.chat_stream.support import _build_chat_app, _client

pytestmark = pytest.mark.integration


class _ChangingMemories:
    """Every search returns a memory nobody has seen before."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.added: list[list[dict]] = []

    async def search(
        self, query: str, key: str, limit: int = 5
    ) -> list[MemorySearchHit]:
        self.queries.append(query)
        n = len(self.queries)
        record = MemoryRecord(id=f"m{n}", text=f"Memory {n}", key=key)
        return [MemorySearchHit(record=record, score=1.0)]

    async def add(self, messages: list[dict], key: str) -> None:
        self.added.append(messages)


def _texts(message: dict) -> list[str]:
    content = message["content"]
    if isinstance(content, str):
        return [content]
    return [block["text"] for block in content if block["type"] == "text"]


@pytest.mark.asyncio
async def test_memories_keep_the_prompt_and_history_the_same_across_turns(
    seeded_chat, redis_client, redis_keys, monkeypatch
):
    chat_id, _user_id, model_id = seeded_chat
    monkeypatch.setattr("routers.chat.resolve_memory_mode", lambda *_: MemoryMode.CHAT)
    memories = _ChangingMemories()
    llm = GatedRecordingLLM([("text", "First answer.")], model_id)
    app = _build_chat_app(llm, redis_client, model_id)
    app.state.memory_provider = memories
    repo = MessagesRepository()

    async with _client(app) as client:
        await collect_sse_events(client, chat_id)

    assistant = (await repo.get_active_path(chat_id))[-1]
    await repo.create(
        chat_id, {"role": "user", "content": "A new topic"}, parent_id=assistant.id
    )
    llm.responses = [("text", "Second answer.")]
    async with _client(app) as client:
        await collect_sse_events(client, chat_id)

    first_call, second_call = llm.calls[0], llm.calls[-1]
    assert second_call["system_prompt"] == first_call["system_prompt"]
    assert "Memory 1" not in first_call["system_prompt"]
    assert (
        second_call["messages"][: len(first_call["messages"])] == first_call["messages"]
    )

    # Each turn searched once, with its own message, and the model saw both
    # results on the messages they were found for.
    first_question = user_text(first_call["messages"][-1])
    assert memories.queries == [first_question, "A new topic"]
    assert any("Memory 1" in t for t in _texts(first_call["messages"][-1]))
    newest = _texts(second_call["messages"][-1])
    assert any("Memory 2" in t for t in newest)
    assert not any("Memory 1" in t for t in newest)

    # Memories never reach storage or what gets written back to memory.
    stored = await repo.get_active_path(chat_id)
    assert not any("Memory" in str(row.message) for row in stored)
    assert not any("Memory" in str(turn) for turn in memories.added)


class _RepeatingMemories:
    """Finds the same standing memory every time, plus one new one."""

    def __init__(self) -> None:
        self.calls = 0

    async def search(
        self, query: str, key: str, limit: int = 5
    ) -> list[MemorySearchHit]:
        self.calls += 1
        texts = ["Works in Pune", f"New fact {self.calls}"]
        return [
            MemorySearchHit(record=MemoryRecord(id=t, text=t, key=key), score=1.0)
            for t in texts
        ]

    async def add(self, messages: list[dict], key: str) -> None:
        pass


@pytest.mark.asyncio
async def test_a_memory_goes_only_on_the_first_message_it_was_found_for(
    redis_client, redis_keys
):
    chat_id = "memories-dedupe-chat"
    now = datetime.now(UTC)
    first = ChatMessage(
        id="m1",
        chat_id=chat_id,
        message_seq_num=1,
        message={"role": "user", "content": "one"},
        created_at=now,
    )
    second = ChatMessage(
        id="m2",
        chat_id=chat_id,
        message_seq_num=2,
        message={"role": "user", "content": "two"},
        created_at=now,
    )
    memories = _RepeatingMemories()
    # Only search is used; the fake doesn't implement the rest of the protocol.
    provider = cast(MemoryProvider, memories)

    await recall_memories(chat_id, [first], provider, "k", redis_client)
    recalled = await recall_memories(
        chat_id, [first, second], provider, "k", redis_client
    )

    assert recalled == {
        "m1": ["Works in Pune", "New fact 1"],
        "m2": ["New fact 2"],
    }
    # What was pinned is the filtered list, so a later turn reads the same.
    again = await recall_memories(chat_id, [first, second], provider, "k", redis_client)
    assert again == recalled
    assert memories.calls == 2


@pytest.mark.asyncio
async def test_an_edited_message_gets_memories_its_old_version_had(
    redis_client, redis_keys
):
    chat_id = "memories-edit-chat"
    now = datetime.now(UTC)
    original = ChatMessage(
        id="m1",
        chat_id=chat_id,
        message_seq_num=1,
        message={"role": "user", "content": "one"},
        created_at=now,
    )
    edited = ChatMessage(
        id="m1-edit",
        chat_id=chat_id,
        message_seq_num=2,
        message={"role": "user", "content": "one, edited"},
        created_at=now,
    )
    memories = _RepeatingMemories()
    provider = cast(MemoryProvider, memories)

    await recall_memories(chat_id, [original], provider, "k", redis_client)
    # The edit is a sibling on a new branch, so the active path no longer
    # holds the original.
    recalled = await recall_memories(chat_id, [edited], provider, "k", redis_client)

    assert recalled["m1-edit"] == ["Works in Pune", "New fact 2"]
