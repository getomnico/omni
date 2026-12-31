"""Types shared by the routers that pick a tier for an Auto chat."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from .tiers import ModelTier

MESSAGE_CHAR_LIMIT = 2_000


@dataclass(frozen=True)
class AttachmentSummary:
    content_type: str
    approx_tokens: int
    is_image: bool


@dataclass(frozen=True)
class RoutingInput:
    """What a router may look at. Never attachment contents."""

    # The first user message, cut to MESSAGE_CHAR_LIMIT characters.
    message: str
    # Of the whole message, before it was cut.
    message_tokens: int
    attachments: tuple[AttachmentSummary, ...]
    mentioned_documents: int
    in_project: bool
    # Display names of the apps the user can search. None when they could
    # not be loaded in time.
    connected_apps: tuple[str, ...] | None = None

    @property
    def has_image(self) -> bool:
        return any(a.is_image for a in self.attachments)

    @property
    def approx_input_tokens(self) -> int:
        return self.message_tokens + sum(a.approx_tokens for a in self.attachments)

    @property
    def word_count(self) -> int:
        return len(self.message.split())


class RoutingFlags(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    simple_lookup: bool
    multi_step_reasoning: bool
    code_or_analysis: bool
    combines_sources: bool
    ambiguous: bool


@dataclass(frozen=True)
class TierDecision:
    tier: ModelTier
    flags: RoutingFlags | None = None


class ModelRouter(Protocol):
    """Picks a tier for the first message of an Auto chat.

    The caller applies a timeout, uses Balanced when this raises, and turns
    the tier into a model, so a router only has to judge the message.
    """

    name: str

    async def route(self, routing_input: RoutingInput) -> TierDecision: ...


class FallbackReason(StrEnum):
    NO_SECONDARY_MODEL = "no_secondary_model"
    USAGE_DENIED = "usage_denied"
    ROUTER_TIMEOUT = "router_timeout"
    ROUTER_ERROR = "router_error"
    # The chosen tier had no eligible model, so a neighbouring tier was used.
    TIER_EMPTY = "tier_empty"
    NO_VISION_MODEL = "no_vision_model"
    NO_FITTING_MODEL = "no_fitting_model"
    NO_RATED_MODEL = "no_rated_model"
    # No provider with a rated model is answering, so all of them were kept.
    ALL_PROVIDERS_DOWN = "all_providers_down"


class RoutingDecision(BaseModel):
    """How an Auto chat got its model. Logged, not stored."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The tier asked for, after the hard rules. The model's own tier can differ.
    tier: ModelTier
    flags: RoutingFlags | None
    router: str
    fallbacks: list[FallbackReason]
    latency_ms: int
    model_id: str
    model_tier: ModelTier | None
    tier_list_version: int
