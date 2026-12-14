"""ToolRegistry: central abstraction for tool collection and dispatch."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from anthropic.types import ToolParam

from db.models import UserConfiguration
from db.tool_approvals import ToolApproval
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
    user_groups: list[str] | None = None
    user_configuration: UserConfiguration | None = None
    original_user_query: str | None = None
    skip_permission_check: bool = False
    # Set per call by the agent loop.
    tool_call_id: str | None = None
    # The approval that let this call run, when the tool needed one.
    approval: ToolApproval | None = None
    emit_progress: ToolProgressSink | None = None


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


@runtime_checkable
class ApprovalWaiver(Protocol):
    """A handler whose approval depends on the call's input, not only its name."""

    def approval_waived(self, tool_name: str, tool_input: dict) -> bool:
        """Whether this call skips the approval requires_approval asks for."""
        ...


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
        return True  # Unknown tools require approval by default

    def approval_waived(self, tool_name: str, tool_input: dict) -> bool:
        for handler in self._handlers:
            if handler.can_handle(tool_name):
                return isinstance(handler, ApprovalWaiver) and handler.approval_waived(
                    tool_name, tool_input
                )
        return False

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
                return await handler.execute(tool_name, tool_input, context)
        return ToolResult(
            content=[{"type": "text", "text": f"Unknown tool: {tool_name}"}],
            is_error=True,
        )
