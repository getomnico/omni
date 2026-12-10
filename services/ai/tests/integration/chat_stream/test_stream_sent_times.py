"""Send times on user messages, and a system prompt that stays the same."""

from __future__ import annotations

import asyncio
import re
import time
from datetime import UTC, datetime

import pytest
from ulid import ULID

from db import MessagesRepository
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client

pytestmark = pytest.mark.integration

_SENT_AT = re.compile(r"<sent_at>(.*)</sent_at>")


def _sent_at_labels(messages: list[dict]) -> list[str]:
    labels: list[str] = []
    for message in messages:
        if message["role"] != "user" or isinstance(message["content"], str):
            continue
        for block in message["content"]:
            if block.get("type") == "text":
                match = _SENT_AT.fullmatch(block["text"])
                if match:
                    labels.append(match.group(1))
    return labels


async def _set_created_at(db_pool, message_id: str, created_at: datetime) -> None:
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE chat_messages SET created_at = $2 WHERE id = $1",
            message_id,
            created_at,
        )


@pytest.mark.asyncio
async def test_user_messages_carry_stored_send_times_across_turns(
    seeded_chat, db_pool, redis_client, redis_keys
):
    chat_id, _user_id, model_id = seeded_chat
    repo = MessagesRepository()
    first_user = (await repo.get_active_path(chat_id))[-1]
    await _set_created_at(
        db_pool, first_user.id, datetime(2026, 1, 5, 9, 15, tzinfo=UTC)
    )

    llm = GatedRecordingLLM([("text", "First answer.")], model_id)
    app = _build_chat_app(llm, redis_client, model_id)
    async with _client(app) as client:
        await collect_sse_events(client, chat_id)

    assistant = (await repo.get_active_path(chat_id))[-1]
    second_user = await repo.create(
        chat_id, {"role": "user", "content": "And now?"}, parent_id=assistant.id
    )
    await _set_created_at(
        db_pool, second_user.id, datetime(2026, 1, 5, 10, 42, tzinfo=UTC)
    )

    llm.responses = [("text", "Second answer.")]
    async with _client(app) as client:
        await collect_sse_events(client, chat_id)

    first_call, second_call = llm.calls[0], llm.calls[-1]
    assert _sent_at_labels(first_call["messages"]) == [
        "Monday, January 05, 2026 09:15 UTC"
    ]
    assert _sent_at_labels(second_call["messages"]) == [
        "Monday, January 05, 2026 09:15 UTC",
        "Monday, January 05, 2026 10:42 UTC",
    ]
    # The second turn starts with exactly what the first turn sent, so the
    # provider can reuse its cached prefix.
    assert second_call["system_prompt"] == first_call["system_prompt"]
    assert (
        second_call["messages"][: len(first_call["messages"])] == first_call["messages"]
    )
    assert "Today's date:" in first_call["system_prompt"]
    assert "Current date and time" not in first_call["system_prompt"]

    # The time is only added to the request, never stored.
    stored = await repo.get_active_path(chat_id)
    assert all("sent_at" not in str(row.message) for row in stored)


@pytest.mark.asyncio
async def test_steering_message_keeps_its_stored_time_on_the_next_turn(
    seeded_chat, db_pool, redis_client, redis_keys, monkeypatch
):
    chat_id, _user_id, model_id = seeded_chat

    # A clock far from the database's: if injection stamped "now" instead of
    # the persisted row's created_at, the two turns would disagree.
    class SkewedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime(2020, 1, 1, 0, 0, tzinfo=UTC)

    monkeypatch.setattr("routers.chat.datetime", SkewedDatetime)

    llm = GatedRecordingLLM(
        [("text", "Initial answer."), ("text", "Follow-up answer.")],
        model_id,
        inter_event_delay=0.05,
    )
    llm.hold(1, at="pre")
    app = _build_chat_app(llm, redis_client, model_id)
    steering_id = str(ULID())
    async with _client(app) as client:
        stream_task = asyncio.create_task(collect_sse_events(client, chat_id))
        deadline = time.monotonic() + 5
        while not llm.calls and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        response = await client.post(
            f"/chat/{chat_id}/steering",
            json={
                "message_id": steering_id,
                "message": {"role": "user", "content": "Use this correction."},
            },
        )
        assert response.status_code == 202
        deadline = time.monotonic() + 5
        while len(llm.calls) < 2 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert len(llm.calls) == 2, "Steering did not trigger a follow-up request"
        llm.release(1)
        await stream_task

    repo = MessagesRepository()
    stored = await repo.get_by_id_in_chat(chat_id, steering_id)
    assert stored is not None
    injected = llm.calls[1]["messages"][-1]

    leaf = (await repo.get_active_path(chat_id))[-1]
    await repo.create(
        chat_id, {"role": "user", "content": "Thanks."}, parent_id=leaf.id
    )
    llm.responses = [("text", "Done.")]
    async with _client(app) as client:
        await collect_sse_events(client, chat_id)

    next_turn = llm.calls[-1]["messages"]
    assert injected in next_turn
    assert _sent_at_labels([injected]) == [
        stored.created_at.astimezone(UTC).strftime("%A, %B %d, %Y %H:%M UTC")
    ]
