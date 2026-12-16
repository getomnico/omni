from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from .registry import active_extensions
from .types import AIExtension, Allow, Deny, GateDecision, UsageAttribution, UsageGate

if TYPE_CHECKING:
    from services.usage import UsageContext

logger = logging.getLogger(__name__)

GATE_TIMEOUT_SECONDS = 0.2


class UsageDeniedError(Exception):
    """Raised before a model call that an extension's usage gate denied."""

    def __init__(self, decision: Deny):
        super().__init__(decision.reason)
        self.decision = decision


async def _check_gate(
    extension: AIExtension, gate: UsageGate, ctx: UsageContext
) -> GateDecision:
    # A broken or slow gate must not take chat down with it, so both fail open.
    try:
        decision = await asyncio.wait_for(gate.check(ctx), GATE_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.error(
            "Usage gate of extension %r took longer than %d ms; allowing the call",
            extension.id,
            GATE_TIMEOUT_SECONDS * 1000,
        )
        return Allow()
    except Exception:
        logger.exception(
            "Usage gate of extension %r raised; allowing the call", extension.id
        )
        return Allow()
    if not isinstance(decision, (Allow, Deny)):
        logger.error(
            "Usage gate of extension %r returned %s instead of Allow or Deny; "
            "allowing the call",
            extension.id,
            type(decision).__name__,
        )
        return Allow()
    return decision


async def enforce_usage_gates(ctx: UsageContext) -> None:
    """Run core's token allowance check, then every extension's usage gate,
    before a model call.

    Raises ``UsageDeniedError`` with the first denial: the allowance first,
    then extensions in load order.
    """
    # Imported here: services.usage imports this package.
    from services.token_allowance import ALLOWANCE_SCOPE, token_allowance_gate

    exceeded = await token_allowance_gate.check(ctx.model_id)
    if exceeded is not None:
        raise UsageDeniedError(
            Deny(
                reason=exceeded.reason,
                scope=ALLOWANCE_SCOPE,
                resets_at=exceeded.resets_at,
            )
        )

    gated = [
        (extension, extension.gate)
        for extension in active_extensions()
        if extension.gate is not None
    ]
    if not gated:
        return
    decisions = await asyncio.gather(
        *(_check_gate(extension, gate, ctx) for extension, gate in gated)
    )
    for decision in decisions:
        if isinstance(decision, Deny):
            raise UsageDeniedError(decision)


async def usage_team_id(ctx: UsageContext) -> str | None:
    """Team id for a ledger row: the first one an extension's enricher gives."""
    for extension in active_extensions():
        if extension.enricher is None:
            continue
        try:
            attribution = await extension.enricher.enrich(ctx)
        except Exception:
            logger.exception(
                "Usage enricher of extension %r raised; storing no team",
                extension.id,
            )
            continue
        if not isinstance(attribution, UsageAttribution):
            logger.error(
                "Usage enricher of extension %r returned %s instead of "
                "UsageAttribution; storing no team",
                extension.id,
                type(attribution).__name__,
            )
            continue
        if attribution.team_id is not None:
            return attribution.team_id
    return None
