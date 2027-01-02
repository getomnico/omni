"""Saving to memory in auto-approve mode: only what the user asked for skips the card."""

from __future__ import annotations

import pytest

from db.memories import MemoriesRepository
from db.tool_approvals import ApprovalSource, ToolApprovalStatus
from memory import MemoryMode
from memory.types import (
    MemoryAuthor,
    MemoryKind,
    MemoryLocation,
    MemorySource,
    MemoryView,
    SaveMemoryRequest,
)
from providers import ProviderError
from tests.integration.chat_stream.test_stream_auto_approve import (
    CheckingLLM,
    approvals,
    of_type,
    run,
    set_mode,
)

pytestmark = pytest.mark.integration

SAVE = {"subject": "Answer length", "content": "Likes short answers.", "kind": "core"}
ASKED = {"asked_to_remember": True, "adds_more": False}


@pytest.fixture(autouse=True)
def memory_on(monkeypatch):
    monkeypatch.setattr("routers.chat.resolve_memory_mode", lambda *_: MemoryMode.ON)


def one_save(model_id: str, replies, tool_input: dict = SAVE) -> CheckingLLM:
    return CheckingLLM(
        [
            (
                "tool_call",
                {"name": "save_memory", "input": tool_input, "id": "toolu_save"},
            ),
            ("text", "Done."),
        ],
        model_id,
        replies,
    )


async def contents(db_pool, user_id: str) -> list[str]:
    entries = await MemoriesRepository(db_pool).list_entries(
        user_id, None, None, limit=10, offset=0
    )
    return [entry.content for entry in entries]


@pytest.mark.usefixtures("redis_keys")
class TestMemoryAutoApprove:
    async def test_asked_for_memory_is_saved_without_a_card(
        self, seeded_chat, redis_client, db_pool
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        llm = one_save(model_id, [ASKED])

        events = await run(llm, redis_client, model_id, chat_id)

        assert of_type(events, "approval_required") == []
        assert await contents(db_pool, user_id) == ["Likes short answers."]
        [row] = await approvals(chat_id)
        assert row.status == ToolApprovalStatus.COMPLETED
        assert row.approval_source is ApprovalSource.MODEL_CHECK
        assert row.source_id is None
        assert '"Hello"' in llm.prompts[0]
        assert "Likes short answers." in llm.prompts[0]

    @pytest.mark.parametrize(
        ("reply", "reason"),
        [
            (
                {**ASKED, "asked_to_remember": False},
                "you didn't clearly ask Omni to remember this",
            ),
            ({**ASKED, "adds_more": True}, "it says more than you did"),
            ({"asked_to_remember": True}, "the automatic check didn't work this time"),
            (
                ProviderError("down", provider_type="test"),
                "the automatic check didn't work this time",
            ),
        ],
    )
    async def test_anything_else_shows_the_card(
        self, seeded_chat, redis_client, db_pool, reply, reason
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")

        events = await run(one_save(model_id, [reply]), redis_client, model_id, chat_id)

        [event] = of_type(events, "approval_required")
        assert event["review_reason"] == reason
        assert await contents(db_pool, user_id) == []

    async def test_ask_first_mode_uses_no_model(
        self, seeded_chat, redis_client, db_pool
    ):
        chat_id, user_id, model_id = seeded_chat
        llm = one_save(model_id, [])

        events = await run(llm, redis_client, model_id, chat_id)

        assert len(of_type(events, "approval_required")) == 1
        assert llm.prompts == []
        assert await contents(db_pool, user_id) == []

    async def test_replacing_an_entry_always_asks(
        self, seeded_chat, redis_client, db_pool
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        await MemoriesRepository(db_pool).save(
            SaveMemoryRequest(
                user_id=user_id,
                view=MemoryView.chat(None),
                location=MemoryLocation.user(),
                kind=MemoryKind.CORE,
                subject="answer LENGTH",
                content="Likes long answers.",
                author=MemoryAuthor(user_id=user_id, source=MemorySource.USER),
            )
        )
        llm = one_save(model_id, [])

        events = await run(llm, redis_client, model_id, chat_id)

        assert len(of_type(events, "approval_required")) == 1
        assert llm.prompts == []
        assert await contents(db_pool, user_id) == ["Likes long answers."]

    async def test_saves_made_at_once_never_push_a_note_out(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        for module in ("db.memories", "tools.memory_handler"):
            monkeypatch.setattr(f"{module}.notes_limit", lambda _location: 1)
        calls = [
            {
                "name": "save_memory",
                "input": {"subject": name, "content": name, "kind": "note"},
                "id": f"toolu_{name}",
            }
            for name in ("first", "second")
        ]
        llm = CheckingLLM(
            [("tool_calls", calls), ("text", "Done.")], model_id, [ASKED, ASKED]
        )

        await run(llm, redis_client, model_id, chat_id)

        assert await contents(db_pool, user_id) == ["first"]
