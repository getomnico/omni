from datetime import UTC, datetime, timedelta
from decimal import Decimal

from db.model_prices import ModelPrice, PriceSource
from pricing.catalog import load_price_file
from pricing.lookup import CallTokens, compute_cost_cents, select_price

NOW = datetime(2026, 12, 10, tzinfo=UTC)


def make_price(
    pattern: str,
    *,
    source: PriceSource = PriceSource.BUILTIN,
    effective_from: datetime = NOW - timedelta(days=30),
    input_per_mtok: str = "3",
    output_per_mtok: str = "15",
    cache_read_per_mtok: str | None = None,
    cache_write_per_mtok: str | None = None,
    per_request: str | None = None,
    price_id: str | None = None,
) -> ModelPrice:
    return ModelPrice(
        id=price_id or pattern,
        provider_type="anthropic",
        model_pattern=pattern,
        input_per_mtok=Decimal(input_per_mtok),
        output_per_mtok=Decimal(output_per_mtok),
        cache_read_per_mtok=(
            Decimal(cache_read_per_mtok) if cache_read_per_mtok else None
        ),
        cache_write_per_mtok=(
            Decimal(cache_write_per_mtok) if cache_write_per_mtok else None
        ),
        per_request=Decimal(per_request) if per_request else None,
        source=source,
        effective_from=effective_from,
        created_at=effective_from,
    )


def test_exact_name_beats_prefix():
    prices = [make_price("claude-x*"), make_price("claude-x-1")]
    assert select_price(prices, "claude-x-1", NOW).id == "claude-x-1"


def test_prefix_matches_dated_names_and_longer_prefix_wins():
    prices = [make_price("claude-x*"), make_price("claude-x-1*")]
    assert select_price(prices, "claude-x-1-20260101", NOW).id == "claude-x-1*"
    assert select_price(prices, "claude-x-2", NOW).id == "claude-x*"


def test_admin_beats_builtin_even_against_a_more_specific_builtin():
    prices = [
        make_price("claude-x-1", source=PriceSource.BUILTIN),
        make_price("claude-x*", source=PriceSource.ADMIN, price_id="admin"),
    ]
    assert select_price(prices, "claude-x-1", NOW).id == "admin"


def test_newest_row_at_or_before_the_call_time_wins():
    old = make_price("m", effective_from=NOW - timedelta(days=10), price_id="old")
    new = make_price("m", effective_from=NOW - timedelta(days=1), price_id="new")
    future = make_price("m", effective_from=NOW + timedelta(days=1), price_id="future")
    prices = [old, new, future]
    assert select_price(prices, "m", NOW).id == "new"
    assert select_price(prices, "m", NOW - timedelta(days=5)).id == "old"
    assert select_price(prices, "m", NOW - timedelta(days=20)) is None


def test_no_match_returns_none():
    assert select_price([make_price("claude-x*")], "gpt-5", NOW) is None
    assert select_price([], "gpt-5", NOW) is None


def test_cost_uses_cache_prices_in_cents():
    price = make_price(
        "m",
        input_per_mtok="3",
        output_per_mtok="15",
        cache_read_per_mtok="0.30",
        cache_write_per_mtok="3.75",
    )
    tokens = CallTokens(
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=2_000_000,
        cache_creation_tokens=400_000,
    )
    # $3 + $1.50 + $0.60 + $1.50 = $6.60
    assert compute_cost_cents(price, tokens) == Decimal("660")


def test_missing_cache_prices_fall_back_to_the_input_price():
    price = make_price("m", input_per_mtok="2", output_per_mtok="10")
    tokens = CallTokens(
        input_tokens=500_000,
        output_tokens=0,
        cache_read_tokens=500_000,
        cache_creation_tokens=500_000,
    )
    assert compute_cost_cents(price, tokens) == Decimal("300")


def test_per_request_price_is_added_per_request():
    price = make_price("m", input_per_mtok="0", output_per_mtok="0", per_request="0.01")
    tokens = CallTokens(input_tokens=1, output_tokens=1, request_count=3)
    assert compute_cost_cents(price, tokens) == Decimal("3")


def test_cost_keeps_six_decimal_places_without_floats():
    price = make_price("m", input_per_mtok="0.075", output_per_mtok="0")
    tokens = CallTokens(input_tokens=1, output_tokens=0)
    assert compute_cost_cents(price, tokens) == Decimal("0.000008")


def test_price_file_parses_and_has_no_duplicate_entries():
    price_file = load_price_file()
    keys = [(e.provider_type, e.model) for e in price_file.prices]
    assert len(keys) == len(set(keys))
    assert all(p.provider_type in price_file.sources for p in price_file.prices)


def test_dated_snapshot_gets_its_own_model_price_not_a_sibling():
    prices = [make_price("gpt-5"), make_price("gpt-5-mini")]
    assert select_price(prices, "gpt-5-2025-08-07", NOW).id == "gpt-5"
    assert select_price(prices, "gpt-5-mini-2025-08-07", NOW).id == "gpt-5-mini"


def test_dated_anthropic_id_gets_opus_5_not_opus_5_5():
    prices = [make_price("claude-opus-5"), make_price("claude-opus-5-5*")]
    assert select_price(prices, "claude-opus-5-20260101", NOW).id == "claude-opus-5"
    assert (
        select_price(prices, "claude-opus-5-5-20260101", NOW).id == "claude-opus-5-5*"
    )
    assert select_price(prices, "claude-opus-5-5", NOW).id == "claude-opus-5-5*"


def test_a_different_suffix_is_not_a_date():
    prices = [make_price("gpt-5")]
    assert select_price(prices, "gpt-5-turbo", NOW) is None
    assert select_price(prices, "gpt-5-2025", NOW) is None


def test_exact_name_beats_the_same_name_with_a_date_pattern():
    prices = [make_price("m"), make_price("m-2025-01-01")]
    assert select_price(prices, "m-2025-01-01", NOW).id == "m-2025-01-01"
