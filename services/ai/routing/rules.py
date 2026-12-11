"""Keyword and size rules, used when the classifier can't answer."""

import re

from .tiers import ModelTier
from .types import RoutingInput, TierDecision

# Below this the opener says too little about where the chat is going.
SHORT_OPENER_WORDS = 4
_LOOKUP_MAX_WORDS = 20
_LONG_MESSAGE_WORDS = 150
_MANY_SOURCES = 3

_LOOKUP_START = re.compile(
    r"^\s*(what('s| is| are)|who('s| is| are)|when (is|was|did|does)|where (is|are|can)"
    r"|find|show me|link to|look up|get me)\b",
    re.IGNORECASE,
)
_CODE = re.compile(
    r"```|\btraceback\b|\bstack ?trace\b|\bexception\b|\bregex\b|\bsql\b"
    r"|\bdef |\bfunction\b|\bclass |\bcompile|\bdebug|\brefactor",
    re.IGNORECASE,
)
_ANALYSIS = re.compile(
    r"\b(analy[sz]e|analysis|compare|comparison|trade-?offs?|evaluate|strategy|plan"
    r"|design|architecture|forecast|root cause|investigate|why)\b",
    re.IGNORECASE,
)


class RuleRouter:
    name = "rules"

    async def route(self, routing_input: RoutingInput) -> TierDecision:
        return TierDecision(tier=rule_tier(routing_input))


def rule_tier(routing_input: RoutingInput) -> ModelTier:
    words = routing_input.word_count
    if words < SHORT_OPENER_WORDS:
        return ModelTier.BALANCED

    sources = len(routing_input.attachments) + routing_input.mentioned_documents
    message = routing_input.message
    is_code = bool(_CODE.search(message))
    is_analysis = bool(_ANALYSIS.search(message))

    if (is_code and is_analysis) or (
        (is_code or is_analysis)
        and (words >= _LONG_MESSAGE_WORDS or sources >= _MANY_SOURCES)
    ):
        return ModelTier.FRONTIER

    if (
        sources == 0
        and words <= _LOOKUP_MAX_WORDS
        and not is_code
        and not is_analysis
        and _LOOKUP_START.search(message)
    ):
        return ModelTier.FAST

    return ModelTier.BALANCED
