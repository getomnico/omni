"""Output limit termination and stream error persistence."""

from __future__ import annotations

import asyncio
import json
import time
from typing import cast
from unittest.mock import AsyncMock
import pytest
from anthropic.types import (
    InputJSONDelta,
    RawContentBlockDeltaEvent,
    RawContentBlockStartEvent,
    RawMessageDeltaEvent,
    TextBlock,
    TextDelta,
    ThinkingBlock,
    ThinkingDelta,
    ToolUseBlock,
)
from anthropic.types.raw_message_delta_event import Delta
from db import MessagesRepository
from services.compaction import ConversationCompactor
from streaming.generate import unanswered_tool_calls
from streaming.run import run_lock_key
from tests.helpers import GatedRecordingLLM, collect_sse_events, message_start_event
from tools import ToolRegistry, ToolResult
from tests.integration.chat_stream.support import (
    ScriptedActionHandler,
    _build_chat_app,
    _client,
    _install_scripted_registry,
)


pytestmark = pytest.mark.integration


class TestOutputLimitTermination:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("content_kind", ["text", "tool_json", "thinking"])
    async def test_max_tokens_persists_error_and_closes_provider_stream(
        self, content_kind, seeded_chat, redis_client, redis_keys, monkeypatch, db_pool
    ):
        chat_id, _user_id, model_id = seeded_chat
        expected_error = (
            "The response reached the model’s output limit and was cut short."
        )

        class TruncatedLLM(GatedRecordingLLM):
            def __init__(self):
                super().__init__([], model_id)
                self.closed_streams = 0

            async def stream_response(self, **kwargs):
                self.calls.append({"messages": kwargs["messages"]})
                try:
                    yield message_start_event()
                    if content_kind == "text":
                        yield RawContentBlockStartEvent(
                            type="content_block_start",
                            index=0,
                            content_block=TextBlock(type="text", text=""),
                        )
                        yield RawContentBlockDeltaEvent(
                            type="content_block_delta",
                            index=0,
                            delta=TextDelta(type="text_delta", text="Partial answer"),
                        )
                    elif content_kind == "tool_json":
                        yield RawContentBlockStartEvent(
                            type="content_block_start",
                            index=0,
                            content_block=ToolUseBlock(
                                type="tool_use",
                                id="toolu_truncated",
                                name="gmail__send_email",
                                input={},
                            ),
                        )
                        yield RawContentBlockDeltaEvent(
                            type="content_block_delta",
                            index=0,
                            delta=InputJSONDelta(
                                type="input_json_delta", partial_json='{"to":'
                            ),
                        )
                    else:
                        yield RawContentBlockStartEvent(
                            type="content_block_start",
                            index=0,
                            content_block=ThinkingBlock(
                                type="thinking", thinking="", signature="signed"
                            ),
                        )
                        yield RawContentBlockDeltaEvent(
                            type="content_block_delta",
                            index=0,
                            delta=ThinkingDelta(
                                type="thinking_delta", thinking="Private reasoning"
                            ),
                        )
                    # Deliberately omit usage and message_stop, then hang until
                    # closed: max_tokens must be terminal without waiting on either.
                    yield RawMessageDeltaEvent.model_construct(
                        type="message_delta",
                        delta=Delta(stop_reason="max_tokens", stop_sequence=None),
                        usage=None,
                    )
                    await asyncio.Event().wait()
                finally:
                    self.closed_streams += 1

        llm = TruncatedLLM()
        handler = ScriptedActionHandler(
            requires_approval=False,
            results=[ToolResult(content=[{"type": "text", "text": "sent"}])],
        )
        _install_scripted_registry(monkeypatch, handler)
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id, timeout=5)
            assert [e[0] for e in events][-1] == "stream_error"
            error_payload = json.loads(events[-1][1])
            assert error_payload == {
                "message": expected_error,
                "kind": "output_limit",
            }
            lock_deadline = time.monotonic() + 5
            while (
                await redis_client.exists(run_lock_key(chat_id))
                and time.monotonic() < lock_deadline
            ):
                await asyncio.sleep(0.01)
            assert await redis_client.exists(run_lock_key(chat_id)) == 0

            # Replaying returns the persisted terminal result without rerunning.
            replay = await collect_sse_events(
                client, chat_id, headers={"Last-Event-ID": "0"}, timeout=5
            )
            assert sum(event_type == "stream_error" for event_type, _, _ in replay) == 1

            # A fresh connection must not rerun the turn, even when nothing
            # visible was kept and the stored assistant row is empty.
            reconnect = await collect_sse_events(client, chat_id, timeout=5)
            assert any(
                event_type == "end_of_stream"
                and json.loads(data)["reason"] == "no_new_message"
                for event_type, data, _ in reconnect
            )

        assert len(llm.calls) == 1, "Output truncation triggered an automatic retry"
        assert llm.closed_streams == 1, "Provider stream was not closed promptly"

        usage_row = None
        deadline = time.monotonic() + 5
        while usage_row is None and time.monotonic() < deadline:
            async with db_pool.acquire() as conn:
                usage_row = await conn.fetchrow(
                    "SELECT input_tokens, output_tokens FROM token_usage_events WHERE chat_id = $1",
                    chat_id,
                )
            if usage_row is None:
                await asyncio.sleep(0.05)
        assert (
            usage_row is not None
        ), "Usage was not saved when the provider stream closed"
        assert usage_row["input_tokens"] == 10

        path = await MessagesRepository().get_active_path(chat_id)
        assert len(path) == 2
        failed = path[-1]
        assert failed.error == error_payload
        assert failed.message["role"] == "assistant"
        assert (
            unanswered_tool_calls([cast(dict, message.message) for message in path])
            == []
        )
        blocks = failed.message["content"]
        assert not any(block.get("type") == "tool_use" for block in blocks)
        if content_kind == "text":
            assert [b["text"] for b in blocks if b.get("type") == "text"] == [
                "Partial answer"
            ]
        elif content_kind == "tool_json":
            assert blocks == []
            assert handler.executions == []
        else:
            assert any(
                block.get("type") == "thinking" and block.get("signature") == "signed"
                for block in blocks
            )

        await MessagesRepository().create(
            chat_id, {"role": "user", "content": "Continue safely"}, parent_id=failed.id
        )
        async with _client(app) as client:
            await collect_sse_events(client, chat_id, timeout=5)
        assert len(llm.calls) == 2
        next_history = llm.calls[1]["messages"]
        assert unanswered_tool_calls(next_history) == []


class TestStreamErrorPersistence:
    """A failed turn is persisted as an assistant row with the `error` column
    set, so a page reload still shows the error."""

    @pytest.mark.asyncio
    async def test_provider_error_persists_error_column(
        self, seeded_chat, redis_client, redis_keys
    ):
        """ProviderError before any content → a new assistant error row is
        persisted with empty content and the error payload matching the
        stream_error SSE event."""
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

        finalized_events = [
            json.loads(data)
            for event_type, data, _sid in events
            if event_type == "message_finalized"
        ]
        event_types = [event_type for event_type, _data, _sid in events]
        assert "message_finalized" in event_types
        assert event_types.index("message_finalized") < event_types.index(
            "stream_error"
        )

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        failed = db_msgs[-1]
        assert finalized_events == [
            {
                "id": failed.id,
                "chat_id": failed.chat_id,
                "parent_id": failed.parent_id,
                "message_seq_num": failed.message_seq_num,
                "message": failed.message,
                "content_text": None,
                "error": failed.error,
                "created_at": failed.created_at.isoformat(),
            }
        ]
        assert failed.message["role"] == "assistant"
        assert failed.error == stream_errors[-1], (
            f"Persisted error {failed.error} != stream_error payload "
            f"{stream_errors[-1]}"
        )
        assert failed.message["content"] == []
        # Only the seeded user message + the failed turn are on the active path.
        assert len(db_msgs) == 2, f"Expected 2 messages, got {len(db_msgs)}"

    @pytest.mark.asyncio
    async def test_partial_content_before_error_is_finalized_with_error(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Content streamed before a mid-stream failure is persisted on the
        SAME row as the error (atomic finalize), and the row survives the
        generator-end cleanup (no empty duplicate row)."""
        from anthropic.types import (
            RawContentBlockDeltaEvent,
            RawContentBlockStartEvent,
            TextBlock,
            TextDelta,
        )

        from providers.types import ProviderError, ProviderType
        from tests.helpers import message_start_event

        chat_id, _user_id, model_id = seeded_chat

        class PartialThenFailLLM(GatedRecordingLLM):
            async def stream_response(self, **kwargs):
                self.calls.append({"kwargs": kwargs})
                yield message_start_event()
                yield RawContentBlockStartEvent(
                    type="content_block_start",
                    index=0,
                    content_block=TextBlock(type="text", text=""),
                )
                yield RawContentBlockDeltaEvent(
                    type="content_block_delta",
                    index=0,
                    delta=TextDelta(type="text_delta", text="Partial answer"),
                )
                raise ProviderError(
                    "Connection reset mid-stream",
                    provider_type=ProviderType.ANTHROPIC,
                    model=model_id,
                    status_code=500,
                )

        llm = PartialThenFailLLM([("text", "unused")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert any(
            event_type == "stream_error" for event_type, _d, _sid in events
        ), f"Expected stream_error, got events: {events}"

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assert (
            len(db_msgs) == 2
        ), f"Expected user + one finalized error row, got {len(db_msgs)} rows"
        failed = db_msgs[-1]
        assert failed.error is not None, "Error column not persisted"
        assert failed.error["message"] == (
            "Failed to generate response: Connection reset mid-stream"
        )
        finalized_events = [
            json.loads(data)
            for event_type, data, _sid in events
            if event_type == "message_finalized"
        ]
        assert len(finalized_events) == 1
        finalized = finalized_events[0]
        assert finalized["id"] == failed.id
        assert finalized["chat_id"] == failed.chat_id
        assert finalized["parent_id"] == failed.parent_id
        assert finalized["message_seq_num"] == failed.message_seq_num
        assert finalized["message"] == failed.message
        assert finalized["content_text"] == "Partial answer"
        assert finalized["error"] == failed.error
        assert finalized["created_at"] == failed.created_at.isoformat()
        text = " ".join(
            b.get("text", "")
            for b in failed.message.get("content", [])
            if b.get("type") == "text"
        )
        assert text == "Partial answer", f"Partial content lost: {text!r}"

    @pytest.mark.asyncio
    async def test_tool_loop_error_uses_last_persisted_parent(
        self, seeded_chat, redis_client, redis_keys
    ):
        """An error in a later iteration after a completed tool-call turn
        persists a SEPARATE error row whose parent is the last persisted row,
        not the request-time parent."""
        from providers.types import ProviderError, ProviderType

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
                ("text", "unused"),
            ],
            model_id,
            fail_on_call=1,
            fail_exc=ProviderError(
                "Upstream timeout",
                provider_type=ProviderType.ANTHROPIC,
                model=model_id,
                status_code=504,
            ),
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert any(
            event_type == "stream_error" for event_type, _d, _sid in events
        ), f"Expected stream_error, got events: {events}"

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        failed = db_msgs[-1]
        assert failed.error is not None, "Error column not persisted"
        assert failed.error["statusCode"] == 504
        # The error row's parent is the tool-result row (last persisted row),
        # not the seeded user message that was the request-time parent.
        assert failed.parent_id == db_msgs[-2].id
        assert db_msgs[-2].message["role"] == "user"
        assert any(
            b.get("type") == "tool_result"
            for b in db_msgs[-2].message.get("content", [])
        ), "Expected a tool_result row between the tool call and the error"

    @pytest.mark.asyncio
    async def test_pre_stream_failure_persists_error_row(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        """A failure before any streaming (conversation prep) still persists an
        assistant error row with empty content."""
        chat_id, _user_id, model_id = seeded_chat

        monkeypatch.setattr(
            ConversationCompactor,
            "prepare_chat_conversation",
            AsyncMock(side_effect=RuntimeError("compaction failed")),
        )

        llm = GatedRecordingLLM([("text", "unused")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert any(
            event_type == "stream_error" for event_type, _d, _sid in events
        ), f"Expected stream_error, got events: {events}"

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assert len(db_msgs) == 2, f"Expected user + error row, got {len(db_msgs)}"
        failed = db_msgs[-1]
        assert failed.message["role"] == "assistant"
        assert failed.message["content"] == []
        assert failed.error is not None
        assert "compaction failed" in failed.error["message"]

    @pytest.mark.asyncio
    async def test_tool_execution_error_after_finalized_row_persists_error(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        """An exception during tool execution (after the tool-call assistant
        row was finalized) still persists a dedicated error row."""
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "search",
                        "input": {"query": "boom"},
                        "id": "toolu_boom",
                    },
                ),
            ],
            model_id,
        )

        async def _raising_execute(*args, **kwargs):
            raise RuntimeError("tool execution crashed")

        monkeypatch.setattr(ToolRegistry, "execute", _raising_execute)

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert any(
            event_type == "stream_error" for event_type, _d, _sid in events
        ), f"Expected stream_error, got events: {events}"

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        failed = db_msgs[-1]
        assert failed.error is not None, "Error column not persisted"
        assert "tool execution crashed" in failed.error["message"]
        # The tool-call assistant row from the finalized turn is still present,
        # and the error row follows it as the new leaf.
        assert any(
            any(
                isinstance(b, dict) and b.get("type") == "tool_use"
                for b in (
                    m.message.get("content")
                    if isinstance(m.message.get("content"), list)
                    else []
                )
            )
            for m in db_msgs
        ), "Expected the tool-call assistant row to remain"

    @pytest.mark.asyncio
    async def test_resume_after_error_does_not_duplicate_error_row(
        self, seeded_chat, redis_client, redis_keys
    ):
        """Replaying the buffered run after a stream_error does not duplicate
        the persisted error row."""
        from providers.types import ProviderError, ProviderType

        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM(
            [("text", "unused")],
            model_id,
            fail_on_call=0,
            fail_exc=ProviderError(
                "boom",
                provider_type=ProviderType.ANTHROPIC,
                model=model_id,
                status_code=500,
            ),
        )

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)
        assert any(
            event_type == "stream_error" for event_type, _d, _sid in events
        ), f"Expected stream_error, got events: {events}"

        # Replay the buffered run from just past its first id-carrying event.
        replay_from = next((sid for _et, _d, sid in events if sid), None)
        assert replay_from, "First event should carry an SSE id for resume"
        async with _client(app) as client:
            replay_events = await collect_sse_events(
                client, chat_id, headers={"Last-Event-ID": replay_from}
            )
        assert any(
            event_type == "stream_error" for event_type, _d, _sid in replay_events
        ), f"Replay did not deliver terminal, got: {replay_events}"
        original_finalized = [
            data
            for event_type, data, _sid in events
            if event_type == "message_finalized"
        ]
        replay_finalized = [
            data
            for event_type, data, _sid in replay_events
            if event_type == "message_finalized"
        ]
        assert len(original_finalized) == 1
        assert replay_finalized == original_finalized

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        error_rows = [m for m in db_msgs if m.error is not None]
        assert (
            len(error_rows) == 1
        ), f"Expected exactly one error row after replay, got {len(error_rows)}"
