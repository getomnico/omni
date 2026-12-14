from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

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


@dataclass(frozen=True)
class UsageAttribution:
    team_id: str | None


class UsageGate(Protocol):
    async def check(self, ctx: UsageContext) -> GateDecision: ...


class UsageEnricher(Protocol):
    async def enrich(self, ctx: UsageContext) -> UsageAttribution: ...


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

    async def shutdown(self) -> None:
        return None
