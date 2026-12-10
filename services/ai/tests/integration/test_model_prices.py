"""Integration tests for model prices and the cost stored on ledger rows."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from ulid import ULID

from db.model_prices import ModelPricesRepository, NewModelPrice
from db.usage_events import UsageEventsRepository
from pricing.catalog import load_price_file, sync_builtin_prices
from services.usage import TokenCounts, UsageContext, UsagePurpose, _persist_usage

pytestmark = pytest.mark.integration

PRICE_MODEL = "price-test-model"
PROVIDER = "anthropic"


@pytest.fixture
async def price_repo(db_pool):
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM model_prices")
    return ModelPricesRepository(db_pool)


@pytest.fixture
async def events_repo(db_pool):
    return UsageEventsRepository(db_pool)


async def _persist(events_repo, model_name: str, tokens: TokenCounts) -> dict:
    user_id = str(ULID())
    await _persist_usage(
        events_repo,
        UsageContext(
            user_id=user_id,
            model_id=str(ULID()),
            model_name=model_name,
            provider_type=PROVIDER,
            purpose=UsagePurpose.CHAT,
        ),
        tokens,
        latency_ms=None,
    )
    async with events_repo.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM token_usage_events WHERE user_id = $1", user_id
        )
        await conn.execute("DELETE FROM token_usage_events WHERE user_id = $1", user_id)
    return dict(row)


@pytest.mark.asyncio
async def test_priced_call_stores_cost_and_price_id(price_repo, events_repo):
    price = await price_repo.add_admin_override(
        NewModelPrice(
            provider_type=PROVIDER,
            model_pattern=f"{PRICE_MODEL}*",
            input_per_mtok=Decimal("3"),
            output_per_mtok=Decimal("15"),
            cache_read_per_mtok=Decimal("0.30"),
            cache_write_per_mtok=Decimal("3.75"),
        ),
        effective_from=datetime(2020, 1, 1, tzinfo=UTC),
    )

    row = await _persist(
        events_repo,
        f"{PRICE_MODEL}-2026",
        TokenCounts(
            input_tokens=12_345,
            output_tokens=678,
            cache_read_tokens=9_000,
            cache_creation_tokens=1_500,
        ),
    )

    # (12345*3 + 678*15 + 9000*0.30 + 1500*3.75) / 1e6 dollars, in cents
    expected = (
        (
            Decimal(12_345) * 3
            + Decimal(678) * 15
            + Decimal(9_000) * Decimal("0.30")
            + Decimal(1_500) * Decimal("3.75")
        )
        / Decimal(1_000_000)
        * 100
    )
    assert row["cost_cents"].quantize(Decimal("0.00000001")) == expected.quantize(
        Decimal("0.00000001")
    )
    assert row["price_id"] == price.id


@pytest.mark.asyncio
async def test_unpriced_call_leaves_cost_null(price_repo, events_repo):
    row = await _persist(
        events_repo, "no-such-model", TokenCounts(input_tokens=10, output_tokens=10)
    )
    assert row["cost_cents"] is None
    assert row["price_id"] is None


@pytest.mark.asyncio
async def test_syncing_twice_does_not_duplicate_builtin_rows(price_repo):
    await sync_builtin_prices(price_repo)
    async with price_repo.pool.acquire() as conn:
        first = await conn.fetchval("SELECT COUNT(*) FROM model_prices")
    assert first == len(load_price_file().prices)

    assert await sync_builtin_prices(price_repo) == 0
    async with price_repo.pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM model_prices") == first


@pytest.mark.asyncio
async def test_changed_builtin_price_adds_a_row_and_admin_rows_are_left_alone(
    price_repo,
):
    original = NewModelPrice(PROVIDER, "m*", Decimal("1"), Decimal("2"))
    await price_repo.sync_builtin([original])
    override = await price_repo.add_admin_override(
        NewModelPrice(PROVIDER, "m*", Decimal("9"), Decimal("9"))
    )

    changed = NewModelPrice(PROVIDER, "m*", Decimal("1.5"), Decimal("2"))
    assert await price_repo.sync_builtin([changed]) == 1
    assert await price_repo.sync_builtin([changed]) == 0

    rows = await price_repo.list_all()
    assert sorted(r.source.value for r in rows) == ["admin", "builtin", "builtin"]
    assert override.id in {r.id for r in rows}


@pytest.mark.asyncio
async def test_only_admin_rows_can_be_deleted(price_repo):
    await price_repo.sync_builtin(
        [NewModelPrice(PROVIDER, "m", Decimal("1"), Decimal("1"))]
    )
    override = await price_repo.add_admin_override(
        NewModelPrice(PROVIDER, "m", Decimal("2"), Decimal("2"))
    )
    [builtin] = [r for r in await price_repo.list_all() if r.source.value == "builtin"]

    assert not await price_repo.delete_admin_override(builtin.id)
    assert await price_repo.delete_admin_override(override.id)
    assert not await price_repo.delete_admin_override(override.id)
