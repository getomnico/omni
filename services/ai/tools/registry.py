"""ToolRegistry: central abstraction for tool collection and dispatch."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from anthropic.types import ToolParam

from db.models import UserConfiguration
from db.tool_approvals import ToolApproval
from extensions.tool_calls import start_hooks, tool_call_listeners, wait_for_hooks
from extensions.types import AIExtension, ToolCallEvent, ToolCallOutcome
from memory.types import MemoryKind
from tools.omni_tool_result import OAuthRequiredPayload

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolProgressEvent:
    """A progress update a long-running tool streams to the client while it runs."""

    event_type: str
    data: dict[str, object]


ToolProgressSink = Callable[[ToolProgressEvent], None]


@dataclass
class ToolContext:
    """Shared context passed to all tool handlers during execution."""

    chat_id: str
    user_id: str | None
    user_email: str | None = None
    user_configuration: UserConfiguration | None = None
    # The project the chat belongs to, if any.
    project_id: str | None = None
    original_user_query: str | None = None
    # Set per call by the agent loop.
    tool_call_id: str | None = None
    # The approval that let this call run, when the tool needed one.
    approval: ToolApproval | None = None
    emit_progress: ToolProgressSink | None = None
    # The sub-agent run making the call.
    agent_run_id: str | None = None


@dataclass
class ToolResult:
    """Standardized result from tool execution."""

    content: list  # ToolResultBlockParam content blocks
    is_error: bool = False
    # When set, the tool execution surfaced a structured "needs OAuth" prompt
    # instead of a normal result. The router uses this to pause the agent loop
    # and emit an oauth_required SSE frame; `content` carries the encoded
    # envelope so the persisted message rehydrates the same UI on refresh.
    oauth_required: OAuthRequiredPayload | None = None
    # Set when the tool paused on approvals or connections it asked for on its
    # own (a sub-agent's, for `delegate`). The call stays unanswered and the
    # loop stops for the user; running the tool again picks up from there.
    pending_approvals: list[ToolApproval] | None = None


@runtime_checkable
class ToolHandler(Protocol):
    """Interface that all tool handlers implement."""

    def get_tools(self) -> list[ToolParam]:
        """Return LLM tool definitions this handler provides."""
        ...

    def can_handle(self, tool_name: str) -> bool:
        """Whether this handler owns the given tool name."""
        ...

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        """Execute the tool call and return the result."""
        ...

    def requires_approval(self, tool_name: str) -> bool:
        """Whether this tool call needs user approval before execution."""
        ...


@dataclass(frozen=True)
class ToolCallSource:
    """The source action behind a tool. A handler whose tools act on a source
    describes them with a ``tool_call_source(tool_name)`` method."""

    source_id: str
    source_type: str
    source_name: str
    action_name: str
    description: str
    is_write: bool
    # Runs with the source's shared credential rather than the person's own.
    uses_shared_account: bool


@dataclass(frozen=True)
class NewMemory:
    """A memory a call would add, without changing or removing any other."""

    subject: str
    content: str
    kind: MemoryKind
    expires_at: str | None


@runtime_checkable
class MemorySaver(Protocol):
    async def new_memory(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> NewMemory | None: ...


class ToolRegistry:
    """Collects tools from all handlers and dispatches tool calls."""

    def __init__(self) -> None:
        self._handlers: list[ToolHandler] = []

    def register(self, handler: ToolHandler) -> None:
        self._handlers.append(handler)

    def with_handler_replaced(self, old: ToolHandler, new: ToolHandler) -> ToolRegistry:
        copy = ToolRegistry()
        for handler in self._handlers:
            copy.register(new if handler is old else handler)
        return copy

    def get_all_tools(self) -> list[ToolParam]:
        """Collect tool definitions from all handlers for LLM injection."""
        tools: list[ToolParam] = []
        for handler in self._handlers:
            tools.extend(handler.get_tools())
        return tools

    def requires_approval(self, tool_name: str) -> bool:
        """Check if a tool call needs user approval."""
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                return handler.requires_approval(tool_name)
        # An unknown tool only returns an error, so there is nothing to approve.
        # Asking would show a card for a tool the chat no longer has, such as a
        # folder's command tool after the device goes offline.
        return False

    def tool_call_source(self, tool_name: str) -> ToolCallSource | None:
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                return _describe_source(handler, tool_name)
        return None

    async def new_memory(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> NewMemory | None:
        """The memory a call adds. None for any other call, including one that
        would change or remove a saved memory."""
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                if not isinstance(handler, MemorySaver):
                    return None
                return await handler.new_memory(tool_name, tool_input, context)
        return None

    async def input_problem(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> str | None:
        """Why a call can't work, for handlers that can tell before it runs. Checked
        first so that nobody is asked to approve such a call."""
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                check = getattr(handler, "input_problem", None)
                if check is None:
                    return None
                return await check(tool_name, tool_input, context)
        return None

    async def check_oauth_required(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> OAuthRequiredPayload | None:
        """Check whether a tool needs OAuth before any approval/execution."""
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                checker = getattr(handler, "check_oauth_required", None)
                if checker is None:
                    return None
                return await checker(tool_name, tool_input, context)
        return None

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        """Dispatch tool call to the appropriate handler."""
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                listeners = tool_call_listeners()
                if not listeners:
                    return await handler.execute(tool_name, tool_input, context)
                return await _execute_and_report(
                    handler, tool_name, tool_input, context, listeners
                )
        return ToolResult(
            content=[{"type": "text", "text": f"Unknown tool: {tool_name}"}],
            is_error=True,
        )


def _describe_source(handler: ToolHandler, tool_name: str) -> ToolCallSource | None:
    describe = getattr(handler, "tool_call_source", None)
    return describe(tool_name) if describe else None


async def _execute_and_report(
    handler: ToolHandler,
    tool_name: str,
    tool_input: dict,
    context: ToolContext,
    listeners: list[AIExtension],
) -> ToolResult:
    source = _describe_source(handler, tool_name)
    started_at = datetime.now(UTC)
    started = time.monotonic()

    def report(outcome: ToolCallOutcome) -> list[asyncio.Task[None]]:
        return start_hooks(
            listeners,
            ToolCallEvent(
                tool_name=tool_name,
                user_id=context.user_id,
                user_email=context.user_email,
                chat_id=context.chat_id,
                agent_id=None,
                agent_run_id=context.agent_run_id,
                tool_call_id=context.tool_call_id,
                approval_id=context.approval.id if context.approval else None,
                approval_source=(
                    context.approval.approval_source.value
                    if context.approval and context.approval.approval_source
                    else None
                ),
                source_id=source.source_id if source else None,
                source_type=source.source_type if source else None,
                source_name=source.source_name if source else None,
                action_name=source.action_name if source else None,
                is_write=source.is_write if source else None,
                outcome=outcome,
                started_at=started_at,
                duration_ms=round((time.monotonic() - started) * 1000),
            ),
        )

    try:
        result = await handler.execute(tool_name, tool_input, context)
    except asyncio.CancelledError:
        # An external write may have happened. The hooks run on their own.
        report("cancelled")
        raise
    except Exception:
        await wait_for_hooks(report("error"))
        raise
    # A call paused for the user hasn't finished; it runs again later.
    if result.oauth_required is None and not result.pending_approvals:
        await wait_for_hooks(report("error" if result.is_error else "success"))
    return result
