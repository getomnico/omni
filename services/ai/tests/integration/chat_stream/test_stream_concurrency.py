"""Stream status, locking, steering, reconnects and racing connects."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from unittest.mock import AsyncMock
import pytest
from fastapi import FastAPI
from ulid import ULID
import routers.chat as chat_module
from db import MessagesRepository
from db.tool_approvals import ToolApprovalsRepository, ToolApprovalType
from routers import chat_router
from state import AppState
from streaming.run import (
    SteeringQueueEntry,
    acknowledge_steering_message,
    enqueue_steering_message,
    run_lock_key,
    steering_queue_key,
)
from tests.helpers import GatedRecordingLLM, collect_sse_events, user_text
from tools import SearchResponse, SearchResult, ToolResult
from tools.searcher_client import Document
from tools.searcher_tool import SearcherTool
from tests.integration.chat_stream.support import (
    ScriptedActionHandler,
    _FAST_HEARTBEAT_MS,
    _build_chat_app,
    _client,
    _install_scripted_registry,
)


pytestmark = pytest.mark.integration


class TestChatSteering:
    @pytest.mark.asyncio
    async def test_steering_endpoint_reports_inactive_without_persisting(
        self, seeded_chat, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        message_id = str(ULID())
        app = _build_chat_app(GatedRecordingLLM([], model_id), redis_client, model_id)

        async with _client(app) as client:
            response = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": message_id,
                    "message": {"role": "user", "content": "idle message"},
                },
            )

        assert response.status_code == 200
        assert response.json() == {"status": "inactive"}
        assert await MessagesRepository().get_by_id_in_chat(chat_id, message_id) is None

    @pytest.mark.asyncio
    async def test_steering_endpoint_reports_closing(
        self, seeded_chat, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        message_id = str(ULID())
        await redis_client.set(run_lock_key(chat_id), "closing")
        app = _build_chat_app(GatedRecordingLLM([], model_id), redis_client, model_id)

        async with _client(app) as client:
            response = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": message_id,
                    "message": {"role": "user", "content": "closing message"},
                },
            )

        assert response.status_code == 409
        assert response.json() == {"status": "closing"}
        assert await MessagesRepository().get_by_id_in_chat(chat_id, message_id) is None

    @pytest.mark.asyncio
    async def test_ack_preserves_fifo_and_persisted_retry_is_idempotent(
        self, seeded_chat, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await redis_client.set(run_lock_key(chat_id), "open")
        first_id = str(ULID())
        second_id = str(ULID())
        first_message = {"role": "user", "content": "first"}
        second_message = {"role": "user", "content": "second"}
        assert (
            await enqueue_steering_message(
                redis_client, chat_id, first_id, first_message
            )
            == "accepted"
        )
        assert (
            await enqueue_steering_message(
                redis_client, chat_id, second_id, second_message
            )
            == "accepted"
        )

        first_entry = SteeringQueueEntry.from_json(
            await redis_client.lindex(steering_queue_key(chat_id), 0)
        )
        await acknowledge_steering_message(redis_client, chat_id, first_entry, first_id)
        remaining = await redis_client.lrange(steering_queue_key(chat_id), 0, -1)
        assert [
            SteeringQueueEntry.from_json(raw).client_message_id for raw in remaining
        ] == [second_id]
        assert await redis_client.ttl(steering_queue_key(chat_id)) > 0

        app = _build_chat_app(
            GatedRecordingLLM([("text", "unused")], model_id), redis_client, model_id
        )
        async with _client(app) as client:
            retry = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": first_id,
                    "message": {"role": "user", "content": "first"},
                },
            )
        assert retry.status_code == 200
        assert retry.json() == {
            "status": "persisted",
            "persisted": True,
            "message_id": first_id,
            "client_message_id": first_id,
        }

    @pytest.mark.asyncio
    async def test_steering_is_persisted_and_injected_after_final_text(
        self, seeded_chat, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "Initial answer."), ("text", "Follow-up answer.")],
            model_id,
            inter_event_delay=0.05,
        )
        llm.hold(1, at="pre")
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))
            deadline = time.monotonic() + 5
            while len(llm.calls) < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert llm.calls, "The initial provider request did not start"

            steering_id = str(ULID())
            response = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": steering_id,
                    "message": {"role": "user", "content": "Use this correction."},
                },
            )
            assert response.status_code == 202
            retry_response = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": steering_id,
                    "message": {"role": "user", "content": "Use this correction."},
                },
            )
            assert retry_response.status_code == 202

            deadline = time.monotonic() + 5
            while len(llm.calls) < 2 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert len(llm.calls) == 2, "Steering did not trigger a follow-up request"
            llm.release(1)
            await stream_task

        messages = await MessagesRepository().get_active_path(chat_id)
        steering_messages = [
            message for message in messages if message.id == steering_id
        ]
        assert len(steering_messages) == 1
        assert steering_messages[0].message["content"] == "Use this correction."
        assert user_text(llm.calls[1]["messages"][-1]) == "Use this correction."

    @pytest.mark.asyncio
    async def test_steering_follows_the_complete_tool_result_batch(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        handler = ScriptedActionHandler(
            requires_approval=False,
            results=[ToolResult(content=[{"type": "text", "text": "sent"}])],
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "gmail__send_email",
                        "input": {"to": "test@example.com"},
                        "id": "toolu_steering",
                    },
                ),
                ("text", "Follow-up after steering."),
            ],
            model_id,
            inter_event_delay=0.05,
        )
        llm.hold(1, at="pre")
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))
            deadline = time.monotonic() + 5
            while len(llm.calls) < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            steering_id = str(ULID())
            response = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": steering_id,
                    "message": {"role": "user", "content": "Prioritize this."},
                },
            )
            assert response.status_code == 202
            deadline = time.monotonic() + 5
            while len(llm.calls) < 2 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert len(llm.calls) == 2
            llm.release(1)
            await stream_task

        second_messages = llm.calls[1]["messages"]
        assert user_text(second_messages[-1]) == "Prioritize this."
        assert any(
            block.get("type") == "tool_result"
            for block in second_messages[-2]["content"]
        )


class TestStreamStatus:
    """Correctness of the ``stream/status`` endpoint at each lifecycle phase."""

    @pytest.mark.asyncio
    async def test_status_idle_all_flags_false(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Idle (no run active, no buffer) → all flags false."""
        chat_id, _user_id, _model_id = seeded_chat
        app = FastAPI()
        app.state = AppState()
        app.state.redis_client = redis_client
        app.include_router(chat_router)

        async with _client(app) as client:
            resp = await client.get(f"/chat/{chat_id}/stream/status")
            assert resp.status_code == 200
            status = resp.json()
            assert status["running"] is False
            assert status["resumable"] is False
            assert status["pending_approval"] is False
            assert status["pending_oauth"] is False

    @pytest.mark.asyncio
    async def test_status_running_true_during_run_then_false_after(
        self, seeded_chat, redis_client, redis_keys
    ):
        """During a run → ``running=True``, then after the run completes →
        ``running=False, resumable=True``.

        The LLM is gated at ``"pre"`` so the producer stays alive (lock held,
        no events written) while we poll status.  This avoids a race where
        the stream finishes before the status poll catches ``running=True``.
        """
        import time

        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Status check.")], model_id)
        llm.hold(0, at="pre")

        app = _build_chat_app(llm, redis_client, model_id)
        # Separate clients: one for the long-lived stream, one for status
        async with _client(app) as stream_cl, _client(app) as status_cl:
            stream_task = asyncio.create_task(collect_sse_events(stream_cl, chat_id))

            # Poll for running=True (the route handler sets the lock before
            # returning; polling handles any startup delay).
            deadline = time.monotonic() + 5.0
            running = False
            while time.monotonic() < deadline:
                resp = await status_cl.get(f"/chat/{chat_id}/stream/status")
                assert resp.status_code == 200
                status = resp.json()
                if status["running"]:
                    running = True
                    break
                await asyncio.sleep(0.05)

            assert running is True, "Timed out waiting for running=True"

            # Release the LLM so the run completes and the lock is released.
            llm.release(0)
            await stream_task

        async with _client(app) as status_cl:
            resp = await status_cl.get(f"/chat/{chat_id}/stream/status")
            assert resp.status_code == 200
            status = resp.json()
            assert status["running"] is False
            assert status["resumable"] is True


class TestStreamStatusPending:
    """stream/status pending_approval/pending_oauth flags."""

    @pytest.mark.asyncio
    async def test_status_pending_approval_true(
        self, seeded_chat, redis_client, redis_keys
    ):
        """A pending ``ToolApproval`` row with a ``tool_call_id`` that
        matches an active-path ``tool_use`` → ``pending_approval=true``."""
        chat_id, _user_id, model_id = seeded_chat

        # Seed: user msg → assistant with tool_use → user tool_result
        msgs_repo = MessagesRepository()
        active = await msgs_repo.get_active_path(chat_id)
        parent_id = active[-1].id

        tool_use_id = "toolu_for_approval"
        await msgs_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tool_use_id,
                        "name": "search",
                        "input": {"query": "test"},
                    }
                ],
            },
            parent_id=parent_id,
        )

        # Pending approval row
        approvals_repo = ToolApprovalsRepository()
        await approvals_repo.create_pending(
            chat_id=chat_id,
            user_id=_user_id,
            tool_name="search",
            tool_input={"query": "test"},
            tool_call_id=tool_use_id,
            approval_type=ToolApprovalType.APPROVAL,
        )

        # Check status without starting a stream
        app = FastAPI()
        app.state = AppState()
        app.state.redis_client = redis_client
        app.include_router(chat_router)

        async with _client(app) as client:
            resp = await client.get(f"/chat/{chat_id}/stream/status")
            assert resp.status_code == 200
            status = resp.json()
            assert (
                status["pending_approval"] is True
            ), f"Expected pending_approval=True, got {status}"
            assert status["pending_oauth"] is False
            assert status["resumable"] is False


@pytest.mark.slow
class TestLockAndHeartbeat:
    """Lock refresh, heartbeat emission, and vanished-producer detection."""

    @pytest.mark.asyncio
    async def test_consumer_emits_heartbeat_when_idle(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Consumer emits a ``heartbeat`` after ``_STREAM_HEARTBEAT_MS`` of
        idleness.  We make the LLM take a while to produce its first event
        (via a ``pre`` gate released after the heartbeat interval), so the
        consumer idles long enough."""
        chat_id, _user_id, model_id = seeded_chat
        # Gate at "pre" so the producer doesn't write anything for a while
        llm = GatedRecordingLLM([("text", "X.")], model_id)
        llm.hold(0, at="pre")

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait > heartbeat interval while LLM is gated and stream is
            # empty.  During this time the consumer should fire a heartbeat.
            await asyncio.sleep(_FAST_HEARTBEAT_MS / 1000 + 0.5)

            # Now release the LLM so it writes events and the stream
            # completes.
            llm.release(0)

            events = await stream_task

        event_types = [et for et, _d, _sid in events]
        assert (
            "heartbeat" in event_types
        ), f"No heartbeat found in events: {event_types}"

    @pytest.mark.asyncio
    async def test_lock_refresh_keeps_lock_alive_past_ttl(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        """Lock refresh task keeps the producer lock alive while the LLM is
        silent longer than ``_RUN_LOCK_TTL``.

        Strategy: gate the LLM at ``"pre"``, wait past the TTL (which would
        expire without the background refresh), then verify the lock key still
        exists.  Finally release the LLM and consume the stream normally.
        """
        chat_id, _user_id, model_id = seeded_chat
        # Override the _patch_timing values for this test: fast refresh so
        # the lock is renewed well within its short TTL.
        monkeypatch.setattr("streaming.run._LOCK_REFRESH_INTERVAL", 2)
        monkeypatch.setattr("streaming.run._RUN_LOCK_TTL", 5)
        monkeypatch.setattr("routers.chat._RUN_LOCK_TTL", 5)

        llm = GatedRecordingLLM([("text", "OK.")], model_id)
        llm.hold(0, at="pre")

        app = _build_chat_app(llm, redis_client, model_id)
        lock_key = run_lock_key(chat_id)

        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait for the lock to be acquired
            await asyncio.sleep(0.3)
            assert await redis_client.exists(lock_key), "Lock was not acquired"

            # Sleep longer than _RUN_LOCK_TTL (5 s).  Without the refresh
            # background task the lock would expire.  With it the lock stays
            # alive.
            await asyncio.sleep(6)
            assert await redis_client.exists(
                lock_key
            ), "Lock expired even with refresh task running"

            llm.release(0)
            await stream_task

    @pytest.mark.asyncio
    async def test_producer_crash_delivers_stream_error(
        self, seeded_chat, redis_client, redis_keys
    ):
        """The producer encounters an unexpected error while
        streaming → ``stream_error`` event is delivered to the consumer and
        the run lock is cleaned up."""
        import routers.chat as chat_module

        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "Crash.")],
            model_id,
            fail_on_call=0,
            fail_exc=RuntimeError("Unexpected producer crash"),
        )

        app = _build_chat_app(llm, redis_client, model_id)
        lock_key = run_lock_key(chat_id)

        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        # Wait for the producer task to finish its cleanup
        producer_task = chat_module._run_tasks_by_chat.get(chat_id)
        if producer_task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(producer_task, timeout=5)

        event_types = [et for et, _d, _sid in events]
        assert (
            "stream_error" in event_types
        ), f"Expected stream_error, got events: {event_types}"

        # Lock should be cleaned up after the crash
        exists = await redis_client.exists(lock_key)
        assert exists == 0, "Lock was not cleaned up after crash"

    @pytest.mark.asyncio
    async def test_provider_error_stream_error_includes_metadata(
        self, seeded_chat, redis_client, redis_keys
    ):
        """ProviderError stream_error payloads keep provider/model/status details."""
        from providers.types import ProviderError, ProviderType

        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "unused")],
            model_id,
            fail_on_call=0,
            fail_exc=ProviderError(
                "Rate limited",
                provider_type=ProviderType.ANTHROPIC,
                model=model_id,
                status_code=429,
            ),
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        stream_errors = [
            json.loads(data)
            for event_type, data, _sid in events
            if event_type == "stream_error"
        ]
        assert stream_errors, f"Expected stream_error, got events: {events}"
        assert stream_errors[-1] == {
            "message": "Failed to generate response: Rate limited",
            "provider": "anthropic",
            "model": model_id,
            "statusCode": 429,
        }


class TestReconnectActive:
    """Reconnect while the producer is still running (lock alive)."""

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
    async def test_reconnect_while_active_replays_from_zero(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Reconnect while run active, no ``Last-Event-ID`` (page-reload) →
        attaches and replays whole buffer from ``\"0\"``.

        Strategy: LLM emits a tool call → router executes it → tool handler
        blocks on a gate → producer stays alive with events in stream →
        Phase 2 reconnects and reads from "0" → release gate → tool
        completes → LLM finishes → terminal event.
        """
        chat_id, _user_id, model_id = seeded_chat

        # Gated searcher: blocks until we release it.
        # Must provide a ``.client`` attribute (used by ``McpCapabilityHandler``
        # and ``SkillHandler`` in the registry build).
        searcher_gate = asyncio.Event()

        async def gated_handle(_request):
            await searcher_gate.wait()
            return self.MOCK_SEARCH_RESPONSE

        gated_searcher = AsyncMock(spec=SearcherTool)
        gated_searcher.handle = gated_handle
        gated_searcher.client = AsyncMock()

        # Two-turn LLM: tool call then text
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "test"},
                        "id": "toolu_b2_active",
                    },
                ),
                ("text", "Search complete."),
            ],
            model_id,
        )

        app = _build_chat_app(llm, redis_client, model_id)
        app.state.searcher_tool = gated_searcher

        async with _client(app) as stream_cl, _client(app) as ctrl_cl:
            # Phase 1: start the stream in a background task
            stream_task = asyncio.create_task(collect_sse_events(stream_cl, chat_id))

            # Wait for the producer to write the tool-call events and
            # block on the searcher gate
            await asyncio.sleep(0.5)

            # Phase 2: reconnect without Last-Event-ID (page reload)
            reload_events = await collect_sse_events(ctrl_cl, chat_id)

            # Release the searcher gate so the producer finishes
            searcher_gate.set()
            await stream_task

        # Phase 2 should have received the first-turn events (tool call)
        # plus the remaining events and terminal
        reload_msg = [et for et, _d, _sid in reload_events if et == "message"]
        assert reload_msg, "No message events in reload stream"
        assert any(
            et in ("end_of_stream", "stream_error") for et, _d, _ in reload_events
        ), "No terminal event in reload"


class TestRacingConnect:
    """Two concurrent ``GET /chat/{id}/stream`` requests — one wins the
    ``SET NX`` lock, the other attaches as a consumer.  No duplicate DB writes."""

    @pytest.mark.asyncio
    async def test_racing_connect_no_duplicate_db_writes(
        self, seeded_chat, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Racing.")], model_id)
        llm.hold(0, at="pre")

        app = _build_chat_app(llm, redis_client, model_id)
        lock_key = run_lock_key(chat_id)

        async with _client(app) as client1, _client(app) as client2:
            # Stream 1: will acquire the lock and become producer
            stream1_task = asyncio.create_task(collect_sse_events(client1, chat_id))

            # Wait for lock acquisition
            import time

            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if await redis_client.exists(lock_key):
                    break
                await asyncio.sleep(0.05)
            assert await redis_client.exists(lock_key), "Lock not acquired"

            # Stream 2: should detect ``run_active`` and attach as consumer
            stream2_task = asyncio.create_task(collect_sse_events(client2, chat_id))

            # Let stream 2 attach before releasing
            await asyncio.sleep(0.3)
            llm.release(0)

            events1 = await stream1_task
            events2 = await stream2_task

        assert any(
            et in ("end_of_stream", "stream_error") for et, _, _ in events1
        ), "Stream 1 has no terminal"
        assert any(
            et in ("end_of_stream", "stream_error") for et, _, _ in events2
        ), "Stream 2 has no terminal"

        # Exactly one assistant message in the DB — no duplicate writes
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert len(assistant_msgs) == 1, (
            f"Expected 1 assistant message, got {len(assistant_msgs)}. "
            "A duplicate run was created!"
        )
