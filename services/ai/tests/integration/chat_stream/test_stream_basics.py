"""Baseline, resume, multi-turn and history handling of chat streams."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import pytest
import routers.chat as chat_module
from db import MessagesRepository
from streaming.run import cancel_key, run_lock_key, stream_key
from tests.helpers import (
    GatedRecordingLLM,
    assert_sse_wire,
    chunked_text_llm,
    collect_sse_events,
    stream_sse,
)
from tests.integration.chat_stream.support import (
    _FAST_LOCK_TTL,
    _FAST_TTL,
    _build_chat_app,
    _client,
)

pytestmark = pytest.mark.integration


class TestBaseline:
    """Happy-path assertions on the decoupled producer/consumer."""

    @pytest.mark.asyncio
    async def test_happy_path_streams_text_and_persists_assistant(
        self, seeded_chat, db_pool, redis_client, redis_keys
    ):
        """E2E: stream a text response → DB has persisted assistant row;
        consumer events have strictly increasing ``id:`` lines; no duplicate
        writes.

        Also asserts the turn's token usage lands in ``token_usage_events`` —
        regression: the agent loop stops consuming the provider stream at
        ``message_stop``, so ``UsageTracker.save()`` must run on generator
        close (``finally``), not on exhaustion.
        """
        chat_id, user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "This is a test response.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        terminal = [
            (e[0], e[1]) for e in events if e[0] in ("end_of_stream", "stream_error")
        ]
        assert terminal, "Expected a terminal event"
        assert (
            terminal[-1][0] == "end_of_stream"
        ), f"Unexpected terminal: {terminal[-1]}"

        msg_events = [e for e in events if e[0] == "message"]
        assert msg_events, "No message (SDK) events in stream"

        assert_sse_wire(events)

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assert len(db_msgs) >= 2, f"Expected ≥2 messages, got {len(db_msgs)}"
        assert db_msgs[-1].message["role"] == "assistant"
        assistant_text = db_msgs[-1].message["content"]
        if isinstance(assistant_text, list):
            text = " ".join(
                b.get("text", "") for b in assistant_text if b.get("type") == "text"
            )
        else:
            text = str(assistant_text)
        assert "This is a test response." in text

        stream_key_name = stream_key(chat_id)
        exists = await redis_client.exists(stream_key_name)
        assert exists == 1, "Stream key should exist after run completes (within TTL)"

        # The chat turn's token usage must be persisted.  save() is
        # fire-and-forget (an asyncio task), so poll briefly for the row.
        deadline = time.monotonic() + 5.0
        usage_row = None
        while time.monotonic() < deadline:
            async with db_pool.acquire() as conn:
                usage_row = await conn.fetchrow(
                    "SELECT purpose, model_id, user_id, request_count, "
                    "input_tokens, output_tokens FROM token_usage_events "
                    "WHERE chat_id = $1",
                    chat_id,
                )
            if usage_row is not None:
                break
            await asyncio.sleep(0.05)
        assert (
            usage_row is not None
        ), "No token_usage_events row persisted for the chat turn"
        assert usage_row["purpose"] == "chat"
        assert usage_row["model_id"] == model_id
        assert usage_row["user_id"] == user_id
        assert usage_row["request_count"] == 1
        assert usage_row["input_tokens"] == 10
        assert usage_row["output_tokens"] == 10

    @pytest.mark.asyncio
    async def test_message_start_id_matches_db_row(
        self, seeded_chat, redis_client, redis_keys
    ):
        """``message_start``'s ``message.id`` equals the DB-assigned
        ``chat_messages.id`` of the assistant row."""
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Match the message id.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        msg_start_id: str | None = None
        for event_type, data, _sse_id in events:
            if event_type == "message":
                payload = json.loads(data)
                if payload.get("type") == "message_start":
                    msg_start_id = payload["message"]["id"]
                    break
        assert msg_start_id is not None, "No message_start event found"

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_rows = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert assistant_rows, "No assistant message in DB"
        assert (
            assistant_rows[-1].id == msg_start_id
        ), f"message_start id {msg_start_id} != DB id {assistant_rows[-1].id}"


class TestResume:
    """Tests for the ``Last-Event-ID`` resume/reconnect logic."""

    @pytest.mark.asyncio
    async def test_resume_from_last_event_id_yields_suffix_only(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Drop connection at ``id: k``, reconnect with ``Last-Event-ID: k`` →
        suffix events only, no duplicates."""
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "First part. Second part. Final part.")], model_id
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            first_batch: list[tuple[str | None, str, str | None]] = []
            last_sse_id: str | None = None
            async for event_type, data, sse_id in stream_sse(client, chat_id):
                first_batch.append((event_type, data, sse_id))
                if sse_id is not None:
                    last_sse_id = sse_id
                if len(first_batch) >= 4:
                    break

            assert last_sse_id is not None, "No sse_id captured before disconnect"

            suffix_events = await collect_sse_events(
                client, chat_id, headers={"Last-Event-ID": last_sse_id}
            )

        suffix_ids = [sid for _et, _d, sid in suffix_events if sid is not None]
        assert all(
            sid > last_sse_id for sid in suffix_ids
        ), f"Suffix events include ids ≤ {last_sse_id}: {suffix_ids}"

        suffix_terminals = [
            et
            for et, _d, _sid in suffix_events
            if et in ("end_of_stream", "stream_error", "not_resumable")
        ]
        assert suffix_terminals, "No terminal event in suffix"

    @pytest.mark.asyncio
    async def test_reconnect_after_run_replays_suffix(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Reconnect after run finished, within ``_STREAM_TTL``, with a
        ``Last-Event-ID`` → replays from that offset, then buffered
        ``end_of_stream``."""
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Complete stream.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            # Consume the full stream first
            first_events = await collect_sse_events(client, chat_id)
            first_sse_ids = [sid for _et, _d, sid in first_events if sid is not None]
            assert first_sse_ids, "No sse_ids in first stream"
            checkpoint_id = first_sse_ids[len(first_sse_ids) // 2]  # mid-point

            # Reconnect with Last-Event-ID at mid-point
            suffix = await collect_sse_events(
                client, chat_id, headers={"Last-Event-ID": checkpoint_id}
            )

        suffix_ids = [sid for _et, _d, sid in suffix if sid is not None]
        assert all(
            sid > checkpoint_id for sid in suffix_ids
        ), f"Suffix ids not all > {checkpoint_id}: {suffix_ids}"
        assert any(
            et in ("end_of_stream", "stream_error") for et, _d, _ in suffix
        ), "No terminal event in suffix"

    @pytest.mark.asyncio
    async def test_reconnect_after_ttl_returns_not_resumable(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Reconnect after ``_STREAM_TTL`` expired with a ``Last-Event-ID`` →
        ``event: not_resumable`` and no fresh generation."""
        # _STREAM_TTL is already 10s from _patch_timing; the run completes
        # in <1s, so waiting 12s guarantees expiry.
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Transient response.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            first_events = await collect_sse_events(client, chat_id)
            assert first_events, "First stream produced no events"

        # Wait for TTL + margin
        await asyncio.sleep(_FAST_TTL + 3)

        async with _client(app) as client:
            events = await collect_sse_events(
                client, chat_id, headers={"Last-Event-ID": "0"}
            )

        event_types = [et for et, _d, _sid in events]
        assert (
            "not_resumable" in event_types
        ), f"Expected not_resumable, got {event_types}"
        msg_events = [et for et, _d, _sid in events if et == "message"]
        assert not msg_events, f"Got message events after TTL expired: {msg_events}"


class TestMultiTurn:
    """The agent loop runs through multiple LLM + tool-execution iterations."""

    @pytest.mark.asyncio
    async def test_iteration_limit_persists_resumable_error(
        self, seeded_chat, redis_client, monkeypatch
    ):
        from streaming import generate

        monkeypatch.setattr(generate, "AGENT_MAX_ITERATIONS", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "bounded"},
                        "id": "toolu_limit",
                    },
                )
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)
            # The client gets the last event just before the run lets go of its
            # lock, and a request in between replays the run that just ended.
            async with asyncio.timeout(5):
                while await redis_client.exists(run_lock_key(chat_id)):
                    await asyncio.sleep(0.01)
            reloaded_events = await collect_sse_events(client, chat_id)

        assert [e[0] for e in events][-1] == "stream_error"
        error_payload = json.loads(events[-1][1])
        assert error_payload == {
            "message": "The agent reached its iteration limit before completing the request.",
            "kind": "iteration_limit",
        }
        path = await MessagesRepository().get_active_path(chat_id)
        leaf = path[-1]
        assert leaf.message == {"role": "assistant", "content": []}
        assert leaf.error == error_payload
        assert path[-2].message["role"] == "user"
        assert len(llm.calls) == 1
        assert any(
            event_type == "end_of_stream"
            and json.loads(data)["reason"] == "no_new_message"
            for event_type, data, _ in reloaded_events
        ), "Reconnecting to a limited turn must not start another run"

    @pytest.mark.asyncio
    async def test_continue_after_iteration_limit_resumes_with_tool_results(
        self, seeded_chat, redis_client, monkeypatch
    ):
        from streaming import generate

        monkeypatch.setattr(generate, "AGENT_MAX_ITERATIONS", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "bounded"},
                        "id": "toolu_limit",
                    },
                ),
                ("text", "Finished."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            await collect_sse_events(client, chat_id)
            messages_repo = MessagesRepository()
            limited = (await messages_repo.get_active_path(chat_id))[-1]
            await messages_repo.create(
                chat_id,
                {"role": "user", "content": "Continue from where you left off."},
                parent_id=limited.id,
            )
            events = await collect_sse_events(client, chat_id)

        terminal = json.loads(
            next(
                data for event_type, data, _ in events if event_type == "end_of_stream"
            )
        )
        assert terminal["reason"] == "completed"
        resumed_request = llm.calls[-1]["messages"]
        assert any(
            block.get("type") == "tool_result"
            for message in resumed_request
            if isinstance(message.get("content"), list)
            for block in message["content"]
        ), "The resumed run lost the earlier tool results"
        assert not any(
            message["role"] == "assistant" and message.get("content") == []
            for message in resumed_request
        ), "The empty limit marker row was sent to the provider"

    @pytest.mark.asyncio
    async def test_normal_completion_at_limit_has_no_error(
        self, seeded_chat, redis_client, monkeypatch
    ):
        from streaming import generate

        monkeypatch.setattr(generate, "AGENT_MAX_ITERATIONS", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Done.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        terminal = json.loads(
            next(
                data for event_type, data, _ in events if event_type == "end_of_stream"
            )
        )
        assert terminal["reason"] == "completed"
        leaf = (await MessagesRepository().get_active_path(chat_id))[-1]
        assert leaf.error is None

    @pytest.mark.asyncio
    async def test_multi_turn_executes_tool_then_responds(
        self, seeded_chat, redis_client, redis_keys
    ):
        """LLM produces tool_call → router executes tool → LLM second call
        produces text → stream completes with terminal.  Each iteration
        creates a separate assistant message.
        """
        chat_id, _user_id, model_id = seeded_chat

        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "multi-turn"},
                        "id": "toolu_mt",
                    },
                ),
                ("text", "Here are the search results."),
            ],
            model_id,
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert any(
            et in ("end_of_stream", "stream_error") for et, _, _ in events
        ), "No terminal event"

        # Each iteration creates its own assistant message:
        # iteration 1 → tool_use block, iteration 2 → text block
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert len(assistant_msgs) == 2, (
            f"Expected exactly 2 assistant msgs (one per iteration), "
            f"got {len(assistant_msgs)}"
        )

        # At least one has a tool_use block
        assert any(
            any(b.get("type") == "tool_use" for b in m.message.get("content", []))
            for m in assistant_msgs
        ), "No assistant with tool_use block"

        # At least one has a text block
        assert any(
            any(b.get("type") == "text" for b in m.message.get("content", []))
            for m in assistant_msgs
        ), "No assistant with text block"

        # The searcher mock returns empty results (ECONNREFUSED), but the
        # tool executes and produces a tool_result.  The user's next message
        # should contain the tool_result.
        user_msgs = [m for m in db_msgs if m.message["role"] == "user"]
        user_with_tool_result = None
        for um in user_msgs:
            content = um.message.get("content", [])
            if isinstance(content, list) and any(
                b.get("type") == "tool_result" for b in content
            ):
                user_with_tool_result = um
                break
        assert user_with_tool_result is not None, (
            "No user message with tool_result found. " "Tool was not executed."
        )

    @pytest.mark.asyncio
    async def test_thinking_block_keeps_tool_use_index_aligned(
        self, seeded_chat, redis_client, redis_keys
    ):
        """claude-sonnet-5 streams an extended-thinking block before the
        tool_use, shifting the tool_use (and its input deltas) to index 1.

        Regression for the Anthropic 400 ``messages.1.content.1.tool_use.id``
        failure: the stream handler must account for the thinking block, or
        the tool input deltas land on a synthesized ``tool_use`` with an
        empty id that gets persisted and replayed to the API.
        """
        chat_id, _user_id, model_id = seeded_chat

        llm = GatedRecordingLLM(
            [
                (
                    "thinking_tool_call",
                    {
                        "name": "search",
                        "input": {"query": "leave balance"},
                        "id": "toolu_think123",
                    },
                ),
                ("text", "Here is your leave balance."),
            ],
            model_id,
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert any(
            et in ("end_of_stream", "stream_error") for et, _, _ in events
        ), "No terminal event"
        assert not any(
            et == "stream_error" for et, _, _ in events
        ), f"Stream errored: {[e for e in events if e[0] == 'stream_error']}"

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert len(assistant_msgs) == 2, (
            f"Expected 2 assistant msgs (tool turn + text turn), "
            f"got {len(assistant_msgs)}"
        )

        # The tool turn must contain exactly one tool_use with the real id
        # and full input — never a synthesized block with an empty id.
        tool_turn = assistant_msgs[0]
        tool_uses = [
            b
            for b in tool_turn.message.get("content", [])
            if b.get("type") == "tool_use"
        ]
        assert len(tool_uses) == 1, f"Expected exactly 1 tool_use, got {tool_uses}"
        assert tool_uses[0]["id"] == "toolu_think123", tool_uses[0]
        assert tool_uses[0]["input"] == {"query": "leave balance"}, tool_uses[0]

        # The thinking block (with its signature) is preserved so Anthropic
        # can continue the extended-thinking tool-use turn on replay.
        thinking_blocks = [
            b
            for b in tool_turn.message.get("content", [])
            if b.get("type") == "thinking"
        ]
        assert (
            len(thinking_blocks) == 1
        ), f"Expected 1 thinking block, got {thinking_blocks}"
        assert thinking_blocks[0]["signature"] == "sig_test_abc"

        # The second LLM request's history must not contain an empty-id
        # tool_use, and must still reference the original tool_use id.
        second_call_messages = llm.calls[1]["messages"]
        history_tool_uses = [
            b
            for m in second_call_messages
            if isinstance(m.get("content"), list)
            for b in m["content"]
            if b.get("type") == "tool_use"
        ]
        assert all(
            tu["id"] for tu in history_tool_uses
        ), f"Found tool_use with empty id in request history: {history_tool_uses}"
        assert any(
            tu["id"] == "toolu_think123" for tu in history_tool_uses
        ), f"Original tool_use id missing from request history: {history_tool_uses}"


class TestPartialAssistant:
    """Unit-level tests for ``_partial_assistant_message``."""

    def test_partial_assistant_strips_empty_text_blocks(self):
        """Empty text blocks are removed; non-empty text blocks are kept.
        Tool inputs with string JSON are parsed to dict."""
        from anthropic.types import TextBlockParam, ToolUseBlockParam

        from streaming.persist import (
            partial_assistant_message as _partial_assistant_message,
        )

        blocks: list[TextBlockParam | ToolUseBlockParam] = [
            TextBlockParam(type="text", text="   "),  # stripped
            TextBlockParam(type="text", text="Hello"),  # kept
            ToolUseBlockParam(
                type="tool_use",
                id="toolu_test",
                name="test_tool",
                input='{"key": "value"}',  # JSON string → parsed
            ),
        ]

        result = _partial_assistant_message(blocks)
        assert result is not None
        content = result["content"]
        assert len(content) == 2, f"Expected 2 blocks, got {len(content)}"
        assert content[0]["text"] == "Hello"
        assert content[1]["type"] == "tool_use"
        assert content[1]["input"] == {"key": "value"}

    def test_partial_assistant_returns_none_when_all_blocks_empty(self):
        """All-empty blocks → returns None."""
        from anthropic.types import TextBlockParam

        from streaming.persist import (
            partial_assistant_message as _partial_assistant_message,
        )

        result = _partial_assistant_message(
            [
                TextBlockParam(type="text", text=""),
                TextBlockParam(type="text", text="   "),
            ]
        )
        assert result is None

    def test_partial_assistant_parses_empty_tool_input(self):
        """Empty string tool input becomes empty dict."""
        from anthropic.types import ToolUseBlockParam

        from streaming.persist import (
            partial_assistant_message as _partial_assistant_message,
        )

        result = _partial_assistant_message(
            [
                ToolUseBlockParam(
                    type="tool_use",
                    id="toolu_empty",
                    name="empty_tool",
                    input="",
                ),
            ]
        )
        assert result is not None
        assert result["content"][0]["input"] == {}


class TestDropEmpty:
    """``_drop_empty_assistant_messages`` filters out empty assistant rows."""

    @pytest.mark.asyncio
    async def test_drop_empty_assistant_from_history_before_llm_call(
        self, seeded_chat, redis_client, redis_keys
    ):
        """DB history contains an empty assistant row → it is removed before
        the provider call so the LLM never sees it."""
        chat_id, _user_id, model_id = seeded_chat
        msgs_repo = MessagesRepository()

        # Get current user message and append empty assistant + another user msg
        active = await msgs_repo.get_active_path(chat_id)
        parent_id = active[-1].id

        empty_asst = await msgs_repo.create(
            chat_id,
            {"role": "assistant", "content": []},
            parent_id=parent_id,
        )
        await msgs_repo.create(
            chat_id,
            {"role": "user", "content": "Continue"},
            parent_id=empty_asst.id,
        )

        llm = GatedRecordingLLM([("text", "Continuing.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            await collect_sse_events(client, chat_id)

        # The empty assistant should have been dropped from the LLM's history
        assert len(llm.calls) == 1, f"Expected 1 LLM call, got {len(llm.calls)}"
        msgs_for_llm = llm.calls[0]["messages"]
        roles = [m["role"] for m in msgs_for_llm]
        assert roles == ["user", "user"], (
            f"Expected [user, user], got {roles}. " "Empty assistant was not dropped."
        )


class TestEmptyRowDelete:
    """When the run is cancelled before any content block, the early-persisted
    empty assistant row is deleted from the DB."""

    @pytest.mark.asyncio
    async def test_early_cancel_does_not_persist_empty_assistant(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Cancel after ``message_start`` but before content leaves no empty
        assistant event or database row."""
        import routers.chat as chat_module

        chat_id, _user_id, model_id = seeded_chat

        # inter_event_delay > _CANCEL_CHECK_INTERVAL_SECONDS (0.5s) so the
        # cancel check fires between message_start and content_block_start.
        # Since the check runs BEFORE processing the event, content_blocks
        # stays empty and _partial_assistant_message returns None.
        llm = GatedRecordingLLM([("text", "X.")], model_id, inter_event_delay=0.55)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))

            # Wait for ``message_start`` to be processed
            await asyncio.sleep(0.2)

            # Set cancel flag — the cancel check will fire when
            # content_block_start arrives (0.55s after message_start),
            # detect the flag, and break before processing the event.
            await redis_client.set(cancel_key(chat_id), "1", ex=_FAST_LOCK_TTL)

            events = await stream_task

        # Wait for the producer task to finish its cleanup
        producer_task = chat_module._run_tasks_by_chat.get(chat_id)
        if producer_task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(producer_task, timeout=5)

        event_types = [et for et, _d, _sid in events]
        # The pending message_start is suppressed because no content arrived.
        msg_count = sum(1 for et, _, _ in events if et == "message")
        assert msg_count == 0, (
            f"Expected no message events, got {msg_count}. "
            f"Event types: {event_types}"
        )

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assistant_msgs = [m for m in db_msgs if m.message["role"] == "assistant"]
        assert len(assistant_msgs) == 0, (
            f"Expected 0 assistant messages (empty row should be deleted), "
            f"got {len(assistant_msgs)}. "
            f"Event types: {event_types}"
        )


class TestInterruptedToolCall:
    """``_repair_interrupted_tool_calls`` injects ``is_error`` tool_results
    into the LLM history when the DB ends on an unanswered ``tool_use``."""

    @pytest.mark.asyncio
    async def test_repair_interrupted_tool_calls_injects_error_result(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Seed the DB with: user → assistant (tool_use, no tool_result).
        The repair path should inject an ``is_error`` tool_result message
        before the LLM call, and the LLM should receive the repaired history."""
        chat_id, _user_id, model_id = seeded_chat
        msgs_repo = MessagesRepository()

        # Get current user message and append an assistant with an unanswered
        # tool_use (no corresponding tool_result from the user).
        active = await msgs_repo.get_active_path(chat_id)
        parent_id = active[-1].id

        tool_use_id = "toolu_g1_unanswered"
        await msgs_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tool_use_id,
                        "name": "search",
                        "input": {"query": "interrupted"},
                    }
                ],
            },
            parent_id=parent_id,
        )

        llm = GatedRecordingLLM([("text", "Repaired.")], model_id)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            await collect_sse_events(client, chat_id)

        # The LLM should have been called with the repaired history
        assert len(llm.calls) == 1, f"Expected 1 LLM call, got {len(llm.calls)}"
        msgs_for_llm = llm.calls[0]["messages"]

        # The last user message should contain the injected tool_result
        last_user = [m for m in msgs_for_llm if m["role"] == "user"][-1]
        content = last_user.get("content", [])
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        tool_results = [b for b in content if b.get("type") == "tool_result"]
        assert tool_results, (
            "No tool_result injected by repair path. " f"Content: {content}"
        )
        assert tool_results[0]["tool_use_id"] == tool_use_id
        assert (
            tool_results[0]["is_error"] is True
        ), "Repair tool_result should have is_error=True"


class TestLongRunReplay:
    @pytest.mark.asyncio
    async def test_replay_from_start_keeps_the_beginning_of_a_long_answer(
        self, seeded_chat, redis_client, redis_keys
    ):
        """A reload replays from "0" and rebuilds the answer from the deltas,
        so none of them may have been trimmed away."""
        chat_id, _, model_id = seeded_chat
        chunks = [f"{i} " for i in range(8000)]
        app = _build_chat_app(chunked_text_llm(chunks), redis_client, model_id)

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)
            replay = await collect_sse_events(
                client, chat_id, headers={"Last-Event-ID": "0"}
            )

        replayed = [
            payload["delta"]["text"]
            for event_type, data, _ in replay
            if event_type == "message"
            and (payload := json.loads(data))["type"] == "content_block_delta"
        ]
        assert replayed == chunks
