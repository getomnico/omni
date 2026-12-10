import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import IntEnum

from db.model_prices import ModelPrice, PriceSource

_MILLION = Decimal(1_000_000)
_CENTS_PER_DOLLAR = Decimal(100)
_COST_SCALE = Decimal("0.000001")


@dataclass(frozen=True)
class CallTokens:
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    request_count: int = 1


@dataclass(frozen=True)
class CallCost:
    cost_cents: Decimal
    price_id: str


# Snapshot ids end in a date: gpt-5-2025-08-07, claude-opus-5-20260101.
_DATE_SUFFIX = re.compile(r"-(\d{8}|\d{4}-\d{2}-\d{2})$")


class _Match(IntEnum):
    PREFIX = 0
    DATED_EXACT = 1
    EXACT = 2


def _match_kind(pattern: str, model_name: str) -> _Match | None:
    if pattern.endswith("*"):
        return _Match.PREFIX if model_name.startswith(pattern[:-1]) else None
    if pattern == model_name:
        return _Match.EXACT
    if model_name.startswith(pattern) and _DATE_SUFFIX.fullmatch(
        model_name[len(pattern) :]
    ):
        return _Match.DATED_EXACT
    return None


def select_price(
    prices: Iterable[ModelPrice], model_name: str, at: datetime
) -> ModelPrice | None:
    """Pick the price for a call at time ``at``.

    Only rows in effect at ``at`` count. Among those, an admin row beats a
    builtin one, an exact name beats a prefix, a longer prefix beats a shorter
    one, and the newest row beats an older one. An exact name also matches the
    same name with a trailing date, but never a different model.
    """
    candidates: list[tuple[ModelPrice, _Match]] = []
    for price in prices:
        if price.effective_from > at:
            continue
        kind = _match_kind(price.model_pattern, model_name)
        if kind is not None:
            candidates.append((price, kind))
    if not candidates:
        return None

    def rank(candidate: tuple[ModelPrice, _Match]) -> tuple[bool, int, int, datetime]:
        price, kind = candidate
        return (
            price.source == PriceSource.ADMIN,
            kind,
            len(price.model_pattern),
            price.effective_from,
        )

    return max(candidates, key=rank)[0]


def compute_cost_cents(price: ModelPrice, tokens: CallTokens) -> Decimal:
    """Input, cache read and cache write tokens are separate counts that don't overlap."""

    cache_read_price = (
        price.cache_read_per_mtok
        if price.cache_read_per_mtok is not None
        else price.input_per_mtok
    )
    cache_write_price = (
        price.cache_write_per_mtok
        if price.cache_write_per_mtok is not None
        else price.input_per_mtok
    )
    dollars = (
        tokens.input_tokens * price.input_per_mtok
        + tokens.output_tokens * price.output_per_mtok
        + tokens.cache_read_tokens * cache_read_price
        + tokens.cache_creation_tokens * cache_write_price
    ) / _MILLION
    if price.per_request is not None:
        dollars += price.per_request * tokens.request_count
    return (dollars * _CENTS_PER_DOLLAR).quantize(_COST_SCALE)
