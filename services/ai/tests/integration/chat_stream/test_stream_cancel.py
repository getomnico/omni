"""Cancelling chat streams."""

from __future__ import annotations

import asyncio
import contextlib
import json
from unittest.mock import AsyncMock
import pytest
import routers.chat as chat_module
from db import MessagesRepository
from streaming.persist import sse_event
from streaming.run import cancel_key, run_producer
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tools import SearchResponse, SearchResult
from tools.searcher_client import Document
from tools.searcher_tool import SearcherTool
from tests.integration.chat_stream.support import (
    _FAST_LOCK_TTL,
    _build_chat_app,
    _client,
)

pytestmark = pytest.mark.integration


class TestCancel:
    """Graceful stop via the Redis cancel flag."""

    @pytest.mark.asyncio
    async def test_cancel_during_text_stream(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Cancel (cross‑worker style via the Redis flag) during a text
        response → consumer sees terminal event; ``stream/status`` later
        shows ``running=false``."""
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Response.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Let the run start and write at least the first event
            await asyncio.sleep(0.3)

            # Set the cancel flag directly (cross‑worker).  The producer's
            # event-loop cancel check (every 0.5s with our patch) will
            # detect it and finalize.
            await redis_client.set(cancel_key(chat_id), "1", ex=_FAST_LOCK_TTL)

            # Wait for cancel check + margin
            await asyncio.sleep(1.0)

            events = await stream_task

        terminal = [
            (et, d) for et, d, _ in events if et in ("end_of_stream", "stream_error")
        ]
        assert terminal, "No terminal event after cancel"

        async with _client(app) as status_client:
            resp = await status_client.get(f"/chat/{chat_id}/stream/status")
            assert resp.status_code == 200
            assert resp.json()["running"] is False

    @pytest.mark.asyncio
    async def test_pre_set_cancel_flag_cleaned_on_fresh_start(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Cancel flag set with no producer running (cross‑worker) →
        subsequent stream starts cleanly (key cleaned up)."""
        chat_id, _user_id, model_id = seeded_chat

        await redis_client.set(cancel_key(chat_id), "1", ex=300)

        llm = GatedRecordingLLM([("text", "I should be generated.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        terminal = [
            et for et, _d, _ in events if et in ("end_of_stream", "stream_error")
        ]
        assert terminal, "No terminal event"

        exists = await redis_client.exists(cancel_key(chat_id))
        assert exists == 0, "Cancel key was not cleaned up by producer"

    @pytest.mark.asyncio
    async def test_task_cancel_mid_stream_persists_partial(
        self, seeded_chat, redis_client, redis_keys
    ):
        """``task.cancel()`` (immediate Stop) mid-token-stream persists the
        partial assistant text in the database, so the row survives a page
        reload.

        Strategy: LLM with inter-event delay yields events slowly.  After the
        text_delta is processed (content_blocks has the partial text), cancel
        the producer task directly.  The fixed ``except CancelledError`` handler
        yields ``save_message``, which ``_persist_and_transform`` uses to update
        the early-persisted row instead of deleting it.
        """
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "Partial content after task cancel.")],
            model_id,
            inter_event_delay=0.3,
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait for the LLM to yield text_delta (content accumulated)
            # With inter_event_delay=0.3:
            #   t=0.0 message_start, t=0.3 content_block_start, t=0.6 text_delta
            await asyncio.sleep(0.8)

            # Cancel the producer task directly (immediate Stop)
            task = chat_module._run_tasks_by_chat.get(chat_id)
            assert task is not None, "Producer task not found"
            task.cancel()

            events = await stream_task

        # The stream must terminate with end_of_stream (clean stop, not error)
        assert any(
            et == "end_of_stream" for et, _, _ in events
        ), f"Expected end_of_stream after task.cancel(). Events: {[et for et, _, _ in events]}"

        # The partial assistant message must be persisted with its content
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert assistant_msgs, (
            "No assistant message persisted after task.cancel(). "
            "The partial content was lost!"
        )
        latest_asst = assistant_msgs[-1].message
        content = latest_asst["content"]
        text_blocks = [
            b for b in content if isinstance(b, dict) and b.get("type") == "text"
        ]
        assert text_blocks, "No text block in persisted assistant message"
        text = " ".join(b["text"] for b in text_blocks)
        assert "Partial content" in text, (
            f"Partial assistant text missing after task.cancel(). " f"Got: {text!r}"
        )

    @pytest.mark.asyncio
    async def test_redis_flag_cancel_finalizes_partial_assistant(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Cross-worker Stop via the Redis cancel flag finalizes the
        partial assistant content through the ``if cancelled: yield
        save_message`` checkpoint path (not the ``task.cancel()`` path).

        Strategy: LLM with inter-event delay yields text_delta events
        slowly so content_blocks accumulates content.  After text has
        started flowing, set the Redis cancel flag.  The event-loop
        cancel check (every ``_CANCEL_CHECK_INTERVAL_SECONDS``) detects
        it and finalizes via the checkpoint path.
        """
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "Partial content to persist via Redis flag.")],
            model_id,
            inter_event_delay=0.3,
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait for text_delta to be processed (content_blocks accumulates)
            await asyncio.sleep(0.8)

            # Set the Redis cancel flag (simulates cross-worker Stop)
            await redis_client.set(cancel_key(chat_id), "1", ex=_FAST_LOCK_TTL)

            events = await stream_task

        # The stream must terminate cleanly (not with stream_error)
        assert any(
            et == "end_of_stream" for et, _, _ in events
        ), f"Expected end_of_stream after Redis-flag cancel. Events: {[et for et, _, _ in events]}"

        # The partial assistant message must be persisted
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert assistant_msgs, (
            "No assistant message persisted after Redis-flag cancel. "
            "The partial content was lost!"
        )
        latest_asst = assistant_msgs[-1].message
        content = latest_asst["content"]
        text_blocks = [
            b for b in content if isinstance(b, dict) and b.get("type") == "text"
        ]
        assert text_blocks, "No text block in persisted assistant message"
        text = " ".join(b["text"] for b in text_blocks)
        assert "Partial content" in text, (
            f"Partial assistant text missing after Redis-flag cancel. " f"Got: {text!r}"
        )


class TestCancelEarly:
    """Cancel happens between the LLM's tool_use and tool execution."""

    @pytest.mark.asyncio
    async def test_cancel_before_tool_execution_persists_partial_assistant(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Cancel flag set after the LLM emits a tool_use but before the
        router executes the tool → partial assistant (with the tool_use) is
        persisted; no tool_result row is created.

        Strategy: gate the LLM at ``"pre"`` (no events yet), set cancel,
        then release.  The router processes events and hits the cancel
        check before tool execution.
        """
        chat_id, _user_id, model_id = seeded_chat

        # Use an inter-event delay so the router's cancel check (inside
        # the event loop, every ``_CANCEL_CHECK_INTERVAL_SECONDS``) has
        # time to detect the flag before the tool execution check.
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "cancel me"},
                        "id": "toolu_c2",
                    },
                ),
            ],
            model_id,
            inter_event_delay=0.15,  # 150ms between events → total ~900ms
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait for the LLM to start producing events (message_start
            # through part of the tool_use content blocks)
            await asyncio.sleep(0.5)

            # Set cancel flag — the next cancel check inside the event
            # loop will detect it and break before tool execution.
            await redis_client.set(cancel_key(chat_id), "1", ex=_FAST_LOCK_TTL)

            events = await stream_task

        # Should have received the tool_use events and a terminal
        msg_events = [json.loads(d) for et, d, _ in events if et == "message" and d]
        tool_use_events = [
            e
            for e in msg_events
            if e.get("type") == "content_block_start"
            and e.get("content_block", {}).get("type") == "tool_use"
        ]
        assert tool_use_events, "No tool_use content_block_start in events"

        terminal = [
            et for et, _d, _ in events if et in ("end_of_stream", "stream_error")
        ]
        assert terminal, "No terminal event after cancel"

        # Check that the assistant message with tool_use was persisted
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert assistant_msgs, "No assistant message persisted"
        latest_asst = assistant_msgs[-1].message
        blocks = latest_asst.get("content", [])
        assert any(
            b.get("type") == "tool_use" for b in blocks
        ), "Assistant message lacks tool_use block"

        # No tool_result should be present because the tool was never
        # executed (cancel happened before execution)
        user_msgs = [m for m in db_msgs if m.message["role"] == "user"]
        for um in user_msgs:
            blocks = um.message.get("content", [])
            if isinstance(blocks, list):
                for b in blocks:
                    assert (
                        b.get("type") != "tool_result"
                    ), "tool_result found in user message despite cancel before execution"


class TestCancelMidToolCall:
    """Immediate Stop (``task.cancel()``) while a tool is executing.

    Pins #362's stated goal: stopping mid-tool-call must end generation
    promptly without running further tools or LLM calls, and the prior
    turn's assistant message (with the tool_use block) must be finalized.
    """

    MOCK_SEARCH_RESPONSE = SearchResponse(
        results=[
            SearchResult(
                document=Document(
                    id="doc_1",
                    title="Result",
                    content_type="text",
                    url="",
                    source_type="test",
                ),
                highlights=["test highlight"],
                source_type="test",
            ),
        ],
        total_count=1,
        query_time_ms=5,
    )

    @pytest.mark.asyncio
    async def test_task_cancel_mid_tool_call_ends_promptly(
        self, seeded_chat, redis_client, redis_keys
    ):
        """``task.cancel()`` during tool execution → no further LLM calls
        (no second turn), the prior turn's assistant message (with tool_use)
        is persisted.

        Strategy: multi-turn LLM (tool_call then text), gated searcher that
        blocks until released.  Start the stream, wait for the tool to start
        executing (blocked on the gate), then cancel the producer task.
        """

        chat_id, _user_id, model_id = seeded_chat

        # Gated searcher: blocks until cancelled/never released
        searcher_gate = asyncio.Event()

        async def gated_handle(_request):
            await searcher_gate.wait()
            return self.MOCK_SEARCH_RESPONSE

        gated_searcher = AsyncMock(spec=SearcherTool)
        gated_searcher.handle = gated_handle
        gated_searcher.client = AsyncMock()

        # Multi-turn LLM: tool_call then text (second call should NOT happen)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "test"},
                        "id": "toolu_mt_cancel",
                    },
                ),
                ("text", "This should NOT be reached."),
            ],
            model_id,
        )

        app = _build_chat_app(llm, redis_client, model_id)
        app.state.searcher_tool = gated_searcher

        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait for the LLM to emit tool_use and the router to start
            # executing the tool (which blocks on searcher_gate)
            await asyncio.sleep(0.5)

            # Cancel the producer task (immediate Stop)
            task = chat_module._run_tasks_by_chat.get(chat_id)
            assert task is not None, "Producer task not found"
            task.cancel()

            events = await stream_task

        # No further LLM calls beyond the first (tool_call) turn
        assert len(llm.calls) == 1, (
            f"Expected exactly 1 LLM call (tool_call), "
            f"got {len(llm.calls)}. A second turn was not prevented!"
        )

        # The stream terminated (end_of_stream from the cancel path)
        assert any(
            et == "end_of_stream" for et, _, _ in events
        ), f"No end_of_stream after mid-tool-call cancel. Events: {[et for et, _, _ in events]}"

        # The prior turn's assistant message with tool_use is persisted
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert (
            assistant_msgs
        ), "No assistant message persisted after mid-tool-call cancel."
        latest_asst = assistant_msgs[-1].message
        blocks = latest_asst.get("content", [])
        tool_use_blocks = [
            b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"
        ]
        assert (
            tool_use_blocks
        ), "Prior turn's tool_use was not persisted after mid-tool-call cancel."

        # Exactly one assistant message — no duplicate rows from a
        # late CancelledError handler re-saving the same content_blocks.
        assert len(assistant_msgs) == 1, (
            f"Expected exactly 1 assistant message after mid-tool-call cancel, "
            f"got {len(assistant_msgs)}. A duplicate save was not prevented!"
        )

        # No tool_result should be present because the tool was never
        # executed to completion
        user_msgs = [m for m in db_msgs if m.message["role"] == "user"]
        for um in user_msgs:
            blocks = um.message.get("content", [])
            if isinstance(blocks, list):
                for b in blocks:
                    assert b.get("type") != "tool_result", (
                        "tool_result found in user message despite "
                        "tool being cancelled mid-execution"
                    )


class _BlockingXaddRedis:
    """The real client, except that the second write to the event stream
    hangs, so Stop lands in the producer rather than the agent loop."""

    def __init__(self, client) -> None:
        self._client = client
        self.blocked = asyncio.Event()
        self._writes = 0

    def __getattr__(self, name: str):
        return getattr(self._client, name)

    async def xadd(self, *args, **kwargs):
        self._writes += 1
        if self._writes == 2:
            self.blocked.set()
            await asyncio.Event().wait()
        await self._client.xadd(*args, **kwargs)


@pytest.mark.usefixtures("redis_keys")
class TestStopClosesTheAgentLoop:
    async def test_the_loop_closes_while_the_stop_flag_is_still_set(self, redis_client):
        chat_id = "chat-stop-closes"
        flag_when_closed: list[int] = []

        async def agent_loop():
            try:
                while True:
                    yield sse_event("text", {"text": "working"})
            finally:
                flag_when_closed.append(await redis_client.exists(cancel_key(chat_id)))

        redis = _BlockingXaddRedis(redis_client)
        await redis_client.set(cancel_key(chat_id), "1")
        producer = asyncio.create_task(
            run_producer(redis, chat_id, "user-stop", agent_loop(), None, None)
        )
        await asyncio.wait_for(redis.blocked.wait(), timeout=5)
        producer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(producer, timeout=10)

        assert flag_when_closed == [1]
        assert await redis_client.exists(cancel_key(chat_id)) == 0
