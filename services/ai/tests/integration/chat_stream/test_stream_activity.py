"""The per-user run feed omni-web builds the chat list indicators from."""

from __future__ import annotations

import asyncio
import json

import pytest

from db import MessagesRepository
from streaming.persist import EndOfStreamReason, end_of_stream
from streaming.run import run_producer
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client

pytestmark = pytest.mark.integration


async def _next_event(pubsub) -> dict[str, str]:
    async with asyncio.timeout(10):
        while True:
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=1
            )
            if message is not None:
                return json.loads(message["data"])


@pytest.mark.asyncio
async def test_a_run_is_listed_and_announced_while_it_lasts(
    seeded_chat, redis_client, redis_keys
):
    chat_id, user_id, model_id = seeded_chat
    llm = GatedRecordingLLM([("text", "Done.")], model_id)
    llm.hold(0)
    app = _build_chat_app(llm, redis_client, model_id)

    async with redis_client.pubsub() as pubsub, _client(app) as client:
        await pubsub.subscribe(f"chat:events:{user_id}")
        consumer = asyncio.create_task(collect_sse_events(client, chat_id))

        assert await _next_event(pubsub) == {"type": "run_started", "chatId": chat_id}
        running = await client.get(f"/users/{user_id}/running-chats")
        assert running.json() == {"chat_ids": [chat_id]}

        llm.release(0)
        await consumer

        assert await _next_event(pubsub) == {
            "type": "run_finished",
            "chatId": chat_id,
            "outcome": "completed",
        }
        running = await client.get(f"/users/{user_id}/running-chats")
        assert running.json() == {"chat_ids": []}
        messages = await MessagesRepository().get_by_chat(chat_id)
        prompt = [m for m in messages if m.message["role"] == "user"][-1]
        assert await redis_client.hgetall(f"chat:unread:{user_id}") == {
            chat_id: prompt.id
        }


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_keys")
@pytest.mark.parametrize(
    ("reason", "outcome"),
    [
        (EndOfStreamReason.APPROVAL_REQUIRED, "needs_input"),
        (EndOfStreamReason.OAUTH_REQUIRED, "needs_input"),
        (EndOfStreamReason.COMPLETED, "completed"),
    ],
)
async def test_outcome_follows_how_the_run_ended(redis_client, reason, outcome):
    async def agent_loop():
        yield end_of_stream(reason)

    async with redis_client.pubsub() as pubsub:
        await pubsub.subscribe("chat:events:user-outcome")
        await run_producer(
            redis_client,
            "chat-outcome",
            "user-outcome",
            agent_loop(),
            None,
            None,
        )
        await _next_event(pubsub)
        assert (await _next_event(pubsub))["outcome"] == outcome


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_keys")
async def test_a_crashed_run_is_announced_as_failed(redis_client):
    async def agent_loop():
        raise RuntimeError("boom")
        yield

    async with redis_client.pubsub() as pubsub:
        await pubsub.subscribe("chat:events:user-crash")
        await run_producer(
            redis_client, "chat-crash", "user-crash", agent_loop(), None, None
        )
        await _next_event(pubsub)
        assert (await _next_event(pubsub))["outcome"] == "failed"


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_keys")
async def test_an_unread_chat_keeps_its_oldest_unread_position(redis_client):
    async def agent_loop():
        yield end_of_stream(EndOfStreamReason.COMPLETED)

    for parent_id in ("first-prompt", "second-prompt"):
        await run_producer(
            redis_client,
            "chat-unread",
            "user-unread",
            agent_loop(),
            None,
            parent_id,
        )

    assert await redis_client.hget("chat:unread:user-unread", "chat-unread") == (
        "first-prompt"
    )
    assert await redis_client.ttl("chat:unread:user-unread") > 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_keys")
async def test_a_chat_waits_for_the_user_until_its_next_run(redis_client):
    waiting_key = "chat:waiting:user-waiting"

    async def agent_loop(reason):
        yield end_of_stream(reason)

    async def run(reason):
        await run_producer(
            redis_client,
            "chat-waiting",
            "user-waiting",
            agent_loop(reason),
            None,
            None,
        )

    await run(EndOfStreamReason.APPROVAL_REQUIRED)
    assert await redis_client.smembers(waiting_key) == {"chat-waiting"}
    assert await redis_client.ttl(waiting_key) > 0

    async with redis_client.pubsub() as pubsub:
        await pubsub.subscribe("chat:events:user-waiting")
        next_run = asyncio.create_task(run(EndOfStreamReason.COMPLETED))
        assert (await _next_event(pubsub))["type"] == "run_started"
        assert await redis_client.smembers(waiting_key) == set()
        await next_run

    assert await redis_client.smembers(waiting_key) == set()
