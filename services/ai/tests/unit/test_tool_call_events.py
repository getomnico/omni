"""``on_tool_call``: one event per finished call, from ``ToolRegistry.execute``."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC

import pytest

from extensions import AIExtension, ToolCallEvent
from extensions.registry import set_active_extensions
from extensions.tool_calls import drain_tool_call_hooks
from tools.connector_handler import ConnectorAction, ConnectorToolHandler
from tools.omni_tool_result import OAuthRequiredPayload
from tools.registry import ToolContext, ToolRegistry, ToolResult

MARKER = "SECRET-marker-7f3a"


class Recorder(AIExtension):
    id = "recorder"

    def __init__(self) -> None:
        self.events: list[ToolCallEvent] = []

    async def on_tool_call(self, event: ToolCallEvent) -> None:
        self.events.append(event)


class Raising(AIExtension):
    id = "raising"

    async def on_tool_call(self, event: ToolCallEvent) -> None:
        raise ValueError(MARKER)


class Slow(AIExtension):
    id = "slow"

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.finished = False

    async def on_tool_call(self, event: ToolCallEvent) -> None:
        await asyncio.sleep(self.seconds)
        self.finished = True


class Handler(ConnectorToolHandler):
    """A connector handler whose action does whatever the test says."""

    def __init__(self) -> None:
        super().__init__(connector_manager_url="http://unused", user_id="user-1")
        self._actions["gmail__send"] = ConnectorAction(
            source_id="source-1",
            source_type="gmail",
            source_name="Work mail",
            action_name="send",
            description="Send",
            input_schema={"type": "object"},
            mode="write",
        )
        self.behaviour = ToolResult(content=[{"type": "text", "text": MARKER}])
        self.started = asyncio.Event()

    async def execute(self, tool_name, tool_input, context):
        self.started.set()
        if self.behaviour is None:
            await asyncio.sleep(60)
        if isinstance(self.behaviour, BaseException):
            raise self.behaviour
        return self.behaviour


@pytest.fixture
def recorder():
    recorder = Recorder()
    set_active_extensions([recorder])
    yield recorder
    set_active_extensions([])


@pytest.fixture
def handler() -> Handler:
    return Handler()


@pytest.fixture
def registry(handler) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(handler)
    return registry


def context(**overrides) -> ToolContext:
    fields = {
        "chat_id": "chat-1",
        "user_id": "user-1",
        "user_email": "one@example.com",
        "tool_call_id": "toolu_1",
    }
    return ToolContext(**(fields | overrides))


def call(registry: ToolRegistry, ctx: ToolContext | None = None):
    return registry.execute("gmail__send", {"body": MARKER}, ctx or context())


async def test_connector_call_carries_source_action_and_no_content(registry, recorder):
    result = await call(registry)

    assert result.content[0]["text"] == MARKER
    [event] = recorder.events
    assert (event.tool_name, event.outcome) == ("gmail__send", "success")
    assert (event.source_id, event.source_type, event.source_name) == (
        "source-1",
        "gmail",
        "Work mail",
    )
    assert (event.action_name, event.is_write) == ("send", True)
    assert (event.user_id, event.user_email) == ("user-1", "one@example.com")
    assert (event.chat_id, event.tool_call_id) == ("chat-1", "toolu_1")
    assert event.started_at.tzinfo == UTC and event.duration_ms >= 0
    assert MARKER not in repr(event)


@pytest.mark.parametrize(
    "ctx, expected",
    [
        # An org agent's scheduled run: no user, and no chat.
        (
            context(
                chat_id="run-1",
                agent_run_id="run-1",
                user_id=None,
                user_email="creator@example.com",
            ),
            (None, None, None),
        ),
        # An org agent's chat: tools run with no user, but someone is asking.
        (
            context(user_id=None, acting_user_id="admin-1"),
            ("chat-1", "admin-1", "one@example.com"),
        ),
    ],
)
async def test_who_and_where(registry, recorder, ctx, expected):
    await call(registry, ctx)

    [event] = recorder.events
    assert (event.chat_id, event.user_id, event.user_email) == expected


async def test_error_result(registry, handler, recorder):
    handler.behaviour = ToolResult(content=[], is_error=True)

    await call(registry)

    assert [e.outcome for e in recorder.events] == ["error"]


async def test_raising_handler_propagates_unchanged(registry, handler, recorder):
    handler.behaviour = RuntimeError(MARKER)

    with pytest.raises(RuntimeError) as raised:
        await call(registry)

    assert raised.value is handler.behaviour
    assert [e.outcome for e in recorder.events] == ["error"]
    assert MARKER not in repr(recorder.events)


async def test_cancelled_call(registry, handler, recorder):
    handler.behaviour = None
    task = asyncio.create_task(call(registry))
    await handler.started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await drain_tool_call_hooks()

    assert [e.outcome for e in recorder.events] == ["cancelled"]


async def test_cancel_is_not_delayed_by_a_slow_hook(registry, handler):
    handler.behaviour = None
    slow = Slow(0.2)
    set_active_extensions([slow])
    task = asyncio.create_task(call(registry))
    await handler.started.wait()

    began = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - began < 0.1
    await drain_tool_call_hooks()
    assert slow.finished
    set_active_extensions([])


@pytest.mark.parametrize(
    "paused",
    [
        ToolResult(
            content=[],
            oauth_required=OAuthRequiredPayload(
                source_id="source-1",
                source_type="gmail",
                provider="google",
                oauth_start_url="/start",
            ),
        ),
        ToolResult(content=[], pending_approvals=[object()]),
    ],
)
async def test_paused_call_emits_nothing(registry, handler, recorder, paused):
    handler.behaviour = paused

    await call(registry)

    assert recorder.events == []


async def test_unknown_tool_emits_nothing(registry, recorder):
    result = await registry.execute("nope", {}, context())

    assert result.is_error
    assert recorder.events == []


async def test_raising_hook_is_logged_by_type_only(registry, recorder, caplog):
    set_active_extensions([Raising(), recorder])

    result = await call(registry)

    assert not result.is_error
    assert len(recorder.events) == 1
    assert "'raising'" in caplog.text and "ValueError" in caplog.text
    assert MARKER not in caplog.text


async def test_slow_hook_holds_a_call_about_two_seconds(registry, recorder):
    slow = Slow(10)
    set_active_extensions([slow, recorder])

    began = time.monotonic()
    await call(registry)

    assert 1.9 < time.monotonic() - began < 3
    assert len(recorder.events) == 1
    assert not slow.finished
    # Shutdown gives it a few more seconds, then cancels it.
    await drain_tool_call_hooks()
    assert not slow.finished


async def test_nothing_extra_without_a_listener(registry, handler, monkeypatch):
    set_active_extensions([AIExtension()])
    monkeypatch.setattr(
        handler, "tool_call_source", lambda _name: pytest.fail("looked up")
    )

    await call(registry)

    set_active_extensions([])
