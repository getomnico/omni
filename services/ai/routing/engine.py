"""Run a router with a timeout, fall back to rules, and pick a model."""

import asyncio
import logging
import time
from dataclasses import dataclass

from .rules import RuleRouter
from .selection import RoutableModel, apply_hard_rules, pick_model
from .tiers import ModelTier
from .types import FallbackReason, ModelRouter, RoutingInput, TierDecision

logger = logging.getLogger(__name__)

ROUTER_TIMEOUT_SECONDS = 1.5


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
    router_name = RuleRouter.name

    if router is not None:
        try:
            decision = await asyncio.wait_for(
                router.route(routing_input), timeout=ROUTER_TIMEOUT_SECONDS
            )
            router_name = router.name
        except TimeoutError:
            logger.warning("Router %s timed out; using rules", router.name)
            fallbacks.append(FallbackReason.ROUTER_TIMEOUT)
        except Exception:
            logger.warning("Router %s failed; using rules", router.name, exc_info=True)
            fallbacks.append(FallbackReason.ROUTER_ERROR)

    if decision is None:
        decision = await RuleRouter().route(routing_input)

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
