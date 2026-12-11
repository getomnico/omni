"""Run a router with a timeout and pick a model for the tier it chose."""

import asyncio
import logging
import time
from dataclasses import dataclass

from .selection import RoutableModel, apply_hard_rules, pick_model
from .tiers import ModelTier
from .types import FallbackReason, ModelRouter, RoutingInput, TierDecision

logger = logging.getLogger(__name__)

# Small hosted models such as gpt-5.6-luna take about 2 seconds to classify,
# so a tighter limit makes every Auto chat fall back to the default tier.
ROUTER_TIMEOUT_SECONDS = 4.0
# The tier used when no router can answer.
DEFAULT_TIER = ModelTier.BALANCED
FALLBACK_ROUTER_NAME = "default"


@dataclass(frozen=True)
class RouteResult:
    decision: TierDecision
    router: str
    # The tier asked for, after the hard rules.
    tier: ModelTier
    fallbacks: list[FallbackReason]
    # None when no rated model is configured.
    model: RoutableModel | None
    latency_ms: int


async def route(
    routing_input: RoutingInput,
    models: list[RoutableModel],
    router: ModelRouter | None,
    fallbacks: list[FallbackReason],
) -> RouteResult:
    """``router`` is None when it can't be used; ``fallbacks`` then says why."""
    started = time.monotonic()
    fallbacks = list(fallbacks)
    decision: TierDecision | None = None
    router_name = FALLBACK_ROUTER_NAME

    if router is not None:
        try:
            decision = await asyncio.wait_for(
                router.route(routing_input), timeout=ROUTER_TIMEOUT_SECONDS
            )
            router_name = router.name
        except TimeoutError:
            logger.warning("Router %s timed out; using the default tier", router.name)
            fallbacks.append(FallbackReason.ROUTER_TIMEOUT)
        except Exception:
            logger.warning(
                "Router %s failed; using the default tier", router.name, exc_info=True
            )
            fallbacks.append(FallbackReason.ROUTER_ERROR)

    if decision is None:
        decision = TierDecision(tier=DEFAULT_TIER)

    candidates, tier, rule_fallbacks = apply_hard_rules(
        models, decision.tier, routing_input
    )
    fallbacks.extend(rule_fallbacks)
    pick = pick_model(candidates, tier)
    if pick is None:
        fallbacks.append(FallbackReason.NO_RATED_MODEL)
    else:
        fallbacks.extend(pick.fallbacks)

    return RouteResult(
        decision=decision,
        router=router_name,
        tier=tier,
        fallbacks=fallbacks,
        model=pick.model if pick else None,
        latency_ms=round((time.monotonic() - started) * 1000),
    )
