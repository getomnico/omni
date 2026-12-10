"""Memories travel on user messages, so the system prompt and earlier messages
stay the same from turn to turn."""

from __future__ import annotations

import pytest

from db import MessagesRepository
from memory import MemoryMode, MemoryRecord, MemorySearchHit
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
