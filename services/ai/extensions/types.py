from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from routing.types import ModelRouter
    from services.usage import UsageContext
    from state import AppState
    from tools.registry import ToolHandler


@dataclass(frozen=True)
class Allow:
    pass


@dataclass(frozen=True)
class Deny:
    reason: str
    scope: str
    resets_at: datetime | None = None


GateDecision = Allow | Deny


# Core's built-in toolset for people-directory and org chart tools.
PEOPLE_TOOLSET = "people"


@dataclass(frozen=True)
class ToolsetHandler:
    """A handler whose tools join one of core's built-in toolsets, such as
    ``"people"``, and so stay unloaded until the model loads that toolset."""

    toolset: str
    handler: ToolHandler


@dataclass(frozen=True)
class UsageAttribution:
    team_id: str | None


class UsageGate(Protocol):
    async def check(self, ctx: UsageContext) -> GateDecision: ...


class UsageEnricher(Protocol):
    async def enrich(self, ctx: UsageContext) -> UsageAttribution: ...


ToolCallOutcome = Literal["success", "error", "cancelled"]
ToolApprovalSource = Literal["person", "model_check", "always_allowed"]


@dataclass(frozen=True)
class ToolCallEvent:
    """A tool call that finished. It never holds the call's input or result."""

    tool_name: str
    # The person the call was made for. None for an org agent's scheduled run.
    user_id: str | None
    user_email: str | None
    # None for an agent's scheduled run, which has no chat.
    chat_id: str | None
    agent_id: str | None
    # The agent run or sub-agent run that made the call.
    agent_run_id: str | None
    tool_call_id: str | None
    # The approval that let the call run, when it needed one.
    approval_id: str | None
    # Who approved it. None for approvals older than the record of it.
    approval_source: ToolApprovalSource | None
    # The source and action of a connector tool; all None for other tools.
    source_id: str | None
    source_type: str | None
    source_name: str | None
    action_name: str | None
    is_write: bool | None
    outcome: ToolCallOutcome
    started_at: datetime
    duration_ms: int


class AIExtension:
    """Base class for omni-ai extensions registered under the
    ``omni_ai.extensions`` entry point group."""

    id: str
    gate: UsageGate | None = None
    enricher: UsageEnricher | None = None
    router: ModelRouter | None = None

    async def startup(self, app_state: AppState) -> None:
        return None

    async def tool_handlers(self, app_state: AppState) -> list[ToolHandler]:
        """Tools to offer the model, called each time a chat or agent run
        builds its tools. Return an empty list to offer none."""
        return []

    async def toolset_handlers(self, app_state: AppState) -> list[ToolsetHandler]:
        """Tools to add to core's built-in toolsets, which the model loads only
        when it needs them. Called like ``tool_handlers``."""
        return []

    async def on_tool_call(self, event: ToolCallEvent) -> None:
        """Called after each tool call in a chat, sub-agent or agent run.
        A call waits up to 2 seconds for it."""
        return None

    async def shutdown(self) -> None:
        return None
