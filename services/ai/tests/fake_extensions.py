"""Fake extensions that tests register through the real entry point loader."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from importlib.metadata import EntryPoint

import pytest

from extensions import (
    ENTRY_POINT_GROUP,
    AIExtension,
    Allow,
    Deny,
    GateDecision,
    UsageAttribution,
    start_extensions,
    stop_extensions,
)
from services.usage import UsageContext, UsagePurpose
from state import AppState

DENY_REASON = "You've reached your usage limit for today."
DENY_SCOPE = "user"
DENY_RESETS_AT = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
TEAM_ID = "team-42"

gate_calls: list[UsageContext] = []


class _DenyAllGate:
    async def check(self, ctx: UsageContext) -> GateDecision:
        gate_calls.append(ctx)
        return Deny(reason=DENY_REASON, scope=DENY_SCOPE, resets_at=DENY_RESETS_AT)


class _AllowAllGate:
    async def check(self, ctx: UsageContext) -> GateDecision:
        gate_calls.append(ctx)
        return Allow()


class _RaisingGate:
    async def check(self, ctx: UsageContext) -> GateDecision:
        gate_calls.append(ctx)
        raise RuntimeError("gate backend unavailable")


class _SlowGate:
    async def check(self, ctx: UsageContext) -> GateDecision:
        gate_calls.append(ctx)
        await asyncio.sleep(5)
        return Deny(reason=DENY_REASON, scope=DENY_SCOPE)


class _DenySubagentsGate:
    async def check(self, ctx: UsageContext) -> GateDecision:
        gate_calls.append(ctx)
        if ctx.purpose == UsagePurpose.SUBAGENT:
            return Deny(reason=DENY_REASON, scope=DENY_SCOPE)
        return Allow()


class _TeamEnricher:
    async def enrich(self, ctx: UsageContext) -> UsageAttribution:
        return UsageAttribution(team_id=TEAM_ID)


class _RaisingEnricher:
    async def enrich(self, ctx: UsageContext) -> UsageAttribution:
        raise RuntimeError("directory unavailable")


class DenyingExtension(AIExtension):
    id = "denying"
    gate = _DenyAllGate()


class AllowingExtension(AIExtension):
    id = "allowing"
    gate = _AllowAllGate()


class RaisingGateExtension(AIExtension):
    id = "raising-gate"
    gate = _RaisingGate()


class SlowGateExtension(AIExtension):
    id = "slow-gate"
    gate = _SlowGate()


class SubagentDenyingExtension(AIExtension):
    id = "subagent-denying"
    gate = _DenySubagentsGate()


class TeamEnricherExtension(AIExtension):
    id = "team-enricher"
    enricher = _TeamEnricher()


class RaisingEnricherExtension(AIExtension):
    id = "raising-enricher"
    enricher = _RaisingEnricher()


class FailingStartupExtension(AIExtension):
    id = "failing-startup"

    async def startup(self, app_state: AppState) -> None:
        raise RuntimeError("cannot reach backing service")


class NotAnExtension:
    id = "not-an-extension"


def _entry_points(*values: str) -> list[EntryPoint]:
    return [
        EntryPoint(name=f"ext{i:02d}", value=value, group=ENTRY_POINT_GROUP)
        for i, value in enumerate(values)
    ]


def register_entry_points(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Make ``importlib.metadata.entry_points`` report the named fake classes."""
    eps = _entry_points(*(f"{__name__}:{name}" for name in names))

    def fake_entry_points(*, group: str) -> list[EntryPoint]:
        return eps if group == ENTRY_POINT_GROUP else []

    monkeypatch.setattr("extensions.loader.entry_points", fake_entry_points)


@asynccontextmanager
async def loaded_extensions(
    monkeypatch: pytest.MonkeyPatch, app_state: AppState, *names: str
) -> AsyncIterator[None]:
    register_entry_points(monkeypatch, *names)
    gate_calls.clear()
    await start_extensions(app_state)
    try:
        yield
    finally:
        await stop_extensions(app_state)
        gate_calls.clear()
