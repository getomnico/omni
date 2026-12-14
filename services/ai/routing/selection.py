"""Turn a tier into one of the workspace's models."""

from dataclasses import dataclass

from .tiers import ModelTier
from .types import FallbackReason, RoutingInput

TIER_ORDER = (ModelTier.FAST, ModelTier.BALANCED, ModelTier.FRONTIER)

# Above this, a model whose context length we don't know may not hold the chat.
LARGE_INPUT_TOKENS = 50_000
# System prompt, tool definitions and room for the reply.
PROMPT_OVERHEAD_TOKENS = 30_000


@dataclass(frozen=True)
class RoutableModel:
    record_id: str
    provider_id: str
    display_name: str
    tier: ModelTier
    # Custom models rated by the admin have no score and rank last in their tier.
    score: int
    supports_vision: bool
    context_tokens: int | None
    is_default: bool


@dataclass(frozen=True)
class ModelPick:
    model: RoutableModel
    tier: ModelTier
    fallbacks: list[FallbackReason]


def auto_available(models: list[RoutableModel]) -> bool:
    return len(models) > 0


def tier_search_order(tier: ModelTier) -> list[ModelTier]:
    """The tier itself, then the ones above it, then the ones below, nearest first."""
    i = TIER_ORDER.index(tier)
    return [*TIER_ORDER[i:], *reversed(TIER_ORDER[:i])]


def apply_hard_rules(
    models: list[RoutableModel], tier: ModelTier, routing_input: RoutingInput
) -> tuple[list[RoutableModel], ModelTier, list[FallbackReason]]:
    """Drop models that can't take the input, and move up a tier if unsure they can."""
    fallbacks: list[FallbackReason] = []
    candidates = models

    if routing_input.has_image:
        vision = [m for m in candidates if m.supports_vision]
        if vision:
            candidates = vision
        else:
            fallbacks.append(FallbackReason.NO_VISION_MODEL)

    needed = routing_input.approx_input_tokens + PROMPT_OVERHEAD_TOKENS
    fitting = [
        m for m in candidates if m.context_tokens is None or m.context_tokens >= needed
    ]
    if fitting:
        candidates = fitting
    else:
        fallbacks.append(FallbackReason.NO_FITTING_MODEL)

    if (
        routing_input.approx_input_tokens >= LARGE_INPUT_TOKENS
        and tier != ModelTier.FRONTIER
    ):
        in_tier = [m for m in candidates if m.tier == tier]
        if in_tier and all(m.context_tokens is None for m in in_tier):
            tier = TIER_ORDER[TIER_ORDER.index(tier) + 1]

    return candidates, tier, fallbacks


def pick_model(candidates: list[RoutableModel], tier: ModelTier) -> ModelPick | None:
    for searched in tier_search_order(tier):
        in_tier = [m for m in candidates if m.tier == searched]
        if not in_tier:
            continue
        default = next((m for m in in_tier if m.is_default), None)
        # max() keeps the first of equal scores, so ties go to the list order.
        chosen = default or max(in_tier, key=lambda m: m.score)
        fallbacks = [] if searched == tier else [FallbackReason.TIER_EMPTY]
        return ModelPick(model=chosen, tier=tier, fallbacks=fallbacks)
    return None
