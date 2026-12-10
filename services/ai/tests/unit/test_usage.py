"""Unit tests for UsageTracker and streaming usage attribution."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from anthropic.types import (
    Message,
    MessageDeltaUsage,
    RawMessageDeltaEvent,
    RawMessageStartEvent,
    RawMessageStopEvent,
    Usage,
)
from anthropic.types.message_stream_event import MessageStreamEvent
from anthropic.types.raw_message_delta_event import Delta

from providers.azure_foundry import AzureFoundryProvider
from providers.openai import OpenAIProvider
from services.usage import UsageContext, UsagePurpose, UsageTracker


def _ctx() -> UsageContext:
    return UsageContext(
        user_id="u",
        model_id="m",
        model_name="m",
        provider_type="test",
        purpose=UsagePurpose.CHAT,
    )


async def _drain(stream: AsyncIterator[MessageStreamEvent]) -> None:
    async for _ in stream:
        pass


def _stream_factory(input_tokens: int, output_tokens: int):
    """Simulates a provider that only knows input_tokens at end-of-stream
    (like OpenAI reasoning models / Gemini / openai_compatible)."""

    async def stream() -> AsyncIterator[MessageStreamEvent]:
        yield RawMessageStartEvent(
            type="message_start",
            message=Message(
                id="msg",
                type="message",
                role="assistant",
                content=[],
                model="m",
                usage=Usage(input_tokens=0, output_tokens=0),
            ),
        )
        yield RawMessageDeltaEvent(
            type="message_delta",
            delta=Delta(stop_reason="end_turn"),
            usage=MessageDeltaUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ),
        )
        yield RawMessageStopEvent(type="message_stop")

    return stream


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrap_stream_closes_upstream_on_early_close():
    tracker = UsageTracker(ctx=_ctx(), events_repo=AsyncMock())
    closed = asyncio.Event()

    async def upstream():
        try:
            yield RawMessageStartEvent(
                type="message_start",
                message=Message(
                    id="msg",
                    type="message",
                    role="assistant",
                    content=[],
                    model="m",
                    usage=Usage(input_tokens=123, output_tokens=4),
                ),
            )
            await asyncio.Future()
        finally:
            closed.set()

    wrapped = tracker.wrap_stream(upstream())
    await anext(wrapped)
    await wrapped.aclose()

    assert closed.is_set()
    assert (tracker.input_tokens, tracker.output_tokens) == (123, 4)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrap_stream_preserves_upstream_exception():
    error = RuntimeError("upstream failed")

    async def upstream():
        raise error
        yield  # Keep this an async generator.

    with pytest.raises(RuntimeError) as raised:
        await anext(
            UsageTracker(ctx=_ctx(), events_repo=AsyncMock()).wrap_stream(upstream())
        )

    assert raised.value is error


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrap_stream_preserves_iteration_error_when_close_also_fails(caplog):
    iteration_error = RuntimeError("provider failed")

    class BrokenStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise iteration_error

        async def aclose(self):
            raise RuntimeError("close failed")

    with pytest.raises(RuntimeError) as raised:
        await anext(
            UsageTracker(ctx=_ctx(), events_repo=AsyncMock()).wrap_stream(
                BrokenStream()
            )
        )

    assert raised.value is iteration_error
    assert "Failed to close async stream after iteration failed" in caplog.text


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrap_stream_cancellation_preserves_usage_and_closes_upstream():
    tracker = UsageTracker(ctx=_ctx(), events_repo=AsyncMock())
    closed = asyncio.Event()

    async def upstream():
        try:
            yield RawMessageStartEvent(
                type="message_start",
                message=Message(
                    id="msg",
                    type="message",
                    role="assistant",
                    content=[],
                    model="m",
                    usage=Usage(input_tokens=321, output_tokens=9),
                ),
            )
            await asyncio.Future()
        finally:
            closed.set()

    wrapped = tracker.wrap_stream(upstream())
    await anext(wrapped)
    pending = asyncio.create_task(anext(wrapped))
    await asyncio.sleep(0)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending

    assert closed.is_set()
    assert (tracker.input_tokens, tracker.output_tokens) == (321, 9)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrap_stream_captures_input_tokens_from_message_delta():
    """Providers that report input_tokens only on the final message_delta
    must still end up in the tracker's input_tokens field."""
    tracker = UsageTracker(ctx=_ctx(), events_repo=AsyncMock())

    await _drain(tracker.wrap_stream(_stream_factory(123, 45)()))

    assert tracker.input_tokens == 123
    assert tracker.output_tokens == 45


@pytest.mark.unit
@pytest.mark.asyncio
async def test_concurrent_streams_do_not_clobber_each_other():
    """Two concurrent streams must each end up with their own token counts.
    Regression guard for the old provider.last_usage shared-field race."""
    t1 = UsageTracker(ctx=_ctx(), events_repo=AsyncMock())
    t2 = UsageTracker(ctx=_ctx(), events_repo=AsyncMock())

    await asyncio.gather(
        _drain(t1.wrap_stream(_stream_factory(100, 10)())),
        _drain(t2.wrap_stream(_stream_factory(200, 20)())),
    )

    assert (t1.input_tokens, t1.output_tokens) == (100, 10)
    assert (t2.input_tokens, t2.output_tokens) == (200, 20)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_azure_foundry_streams_propagate_input_tokens():
    """Regression guard for the Azure Foundry input_tokens=0 bug.

    Simulates an OpenAI delegate whose message_start reports input_tokens=0
    (as happens for reasoning models where response.created arrives before
    usage is populated), and only reports real input tokens on the final
    message_delta. UsageTracker must still end with the real count.
    """
    provider = AzureFoundryProvider.__new__(AzureFoundryProvider)
    provider._delegate = OpenAIProvider.__new__(OpenAIProvider)
    provider._delegate.stream_response = lambda **_: _stream_factory(500, 50)()

    tracker = UsageTracker(ctx=_ctx(), events_repo=AsyncMock())

    await _drain(tracker.wrap_stream(provider.stream_response(prompt="hi")))

    assert tracker.input_tokens == 500
    assert tracker.output_tokens == 50
