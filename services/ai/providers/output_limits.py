"""Per-model output token limits.

DEFAULT_MAX_TOKENS is larger than what some older models accept. Requests are
clamped to the model's own limit when it is known, and a limit learned from a
provider's "max tokens too large" rejection is remembered for later requests.
"""

import re

from config import DEFAULT_MAX_TOKENS

from .types import ProviderError, ProviderType

# Models whose output limit is below DEFAULT_MAX_TOKENS's default. Keys are
# matched as substrings of the lowercased model id so prefixed ids (Bedrock's
# "anthropic.claude-3-5-sonnet-...", dated snapshots) match too. Order matters:
# the first match wins, so more specific names come first.
_KNOWN_OUTPUT_LIMITS: tuple[tuple[str, int], ...] = (
    ("gpt-4o", 16_384),
    ("gpt-4.5", 16_384),
    ("gpt-4.1", 32_768),
    ("gpt-4-turbo", 4_096),
    ("gpt-4-1106", 4_096),
    ("gpt-4-0125", 4_096),
    ("gpt-4", 8_192),
    ("gpt-3.5-turbo", 4_096),
    ("claude-3-5-sonnet", 8_192),
    ("claude-3-5-haiku", 8_192),
    ("claude-3-opus", 4_096),
    ("claude-3-sonnet", 4_096),
    ("claude-3-haiku", 4_096),
)

# Error messages that state the model's output limit, per provider:
#   OpenAI:    "... This model supports at most 16384 completion tokens ..."
#   Anthropic: "max_tokens: 32768 > 8192, which is the maximum allowed ..."
#   Bedrock:   "The maximum tokens you requested exceeds the model limit of 4096"
#   DeepSeek and other OpenAI-compatible servers:
#              "Invalid max_tokens value, the valid range of max_tokens is [1, 8192]"
_LIMIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"supports at most (\d+) completion tokens", re.IGNORECASE),
    re.compile(r"max_tokens: \d+ > (\d+)", re.IGNORECASE),
    re.compile(r"exceeds the model limit of (\d+)", re.IGNORECASE),
    re.compile(r"valid range of max_tokens is \[\d+, ?(\d+)\]", re.IGNORECASE),
)
# Gemini: "... supported range is from 1 (inclusive) to 65537 (exclusive)"
_EXCLUSIVE_LIMIT_PATTERN = re.compile(
    r"supported range is from \d+ \(inclusive\) to (\d+) \(exclusive\)",
    re.IGNORECASE,
)

# Anthropic, when input plus max_tokens is over the context window:
#   "input length and `max_tokens` exceed context limit: 188240 + 32768 > 200000"
_CONTEXT_ROOM_PATTERN = re.compile(
    r"input length and `?max_tokens`? exceed context limit: (\d+) \+ \d+ > (\d+)",
    re.IGNORECASE,
)

_learned_limits: dict[tuple[ProviderType, str], int] = {}


def known_output_limit(model: str) -> int | None:
    normalized = model.lower()
    for name, limit in _KNOWN_OUTPUT_LIMITS:
        if name in normalized:
            return limit
    return None


def output_limit_from_error(message: str) -> int | None:
    for pattern in _LIMIT_PATTERNS:
        match = pattern.search(message)
        if match:
            return int(match.group(1))
    match = _EXCLUSIVE_LIMIT_PATTERN.search(message)
    if match:
        return int(match.group(1)) - 1
    return None


def context_room_from_error(message: str) -> int | None:
    """Return the output room left in the context window, if the error states it."""
    match = _CONTEXT_ROOM_PATTERN.search(message)
    if match is None:
        return None
    return int(match.group(2)) - int(match.group(1))


def remember_output_limit(provider_type: ProviderType, model: str, limit: int) -> None:
    _learned_limits[(provider_type, model)] = limit


def learned_output_limit(provider_type: ProviderType, model: str) -> int | None:
    return _learned_limits.get((provider_type, model))


def smaller_max_tokens_from_error(
    error: ProviderError, model: str | None, requested_max_tokens: int
) -> int | None:
    """Return a max_tokens the provider will accept, if its error names one.

    A model limit is remembered so later requests start under it. Room left in
    the context window only applies to this request, so it is not remembered.
    """
    model_limit = output_limit_from_error(error.message)
    if model_limit is not None and model_limit < requested_max_tokens:
        if model is not None:
            remember_output_limit(error.provider_type, model, model_limit)
        return model_limit
    room = context_room_from_error(error.message)
    if room is not None and 0 < room < requested_max_tokens:
        return room
    return None


def resolve_max_output_tokens(
    model_limit: int | None,
    *,
    context_window_tokens: int | None = None,
    estimated_input_tokens: int | None = None,
    min_output_tokens: int = 0,
    safety_margin_ratio: float = 0.0,
) -> int:
    """Pick max_tokens for one request.

    Starts from DEFAULT_MAX_TOKENS, clamps to the model's limit, and, when the
    input size is known, shrinks to the room left in the context window so a
    long conversation gets a shorter reply instead of a rejected request. It
    never shrinks below ``min_output_tokens``, the room compaction keeps free.
    """
    limit = DEFAULT_MAX_TOKENS
    if model_limit is not None:
        limit = min(limit, model_limit)
    if context_window_tokens is not None and estimated_input_tokens is not None:
        margin = int(context_window_tokens * safety_margin_ratio)
        room = context_window_tokens - estimated_input_tokens - margin
        limit = min(limit, max(room, min(min_output_tokens, limit)))
    return max(1, limit)
