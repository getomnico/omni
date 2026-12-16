"""Integration tests for the monthly token allowance of model providers."""

from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from db.token_allowance import TokenAllowanceRepository
from db.usage_events import UsageEvent, UsageEventKind, UsageEventsRepository
from db.usage_rollup import roll_up_batch
from extensions import UsageDeniedError, enforce_usage_gates
from services.token_allowance import (
    ALLOWANCE_SCOPE,
    TokenAllowanceGate,
    next_month_start,
)
from services.usage import UsageContext, UsagePurpose

pytestmark = pytest.mark.integration

TZ = "UTC"


async def _seed_provider(
    conn, allowance: int | None, models: int = 1
) -> tuple[str, list[str]]:
    provider_id = str(ULID())
    await conn.execute(
        "INSERT INTO model_providers (id, name, provider_type, config, monthly_token_allowance) "
        "VALUES ($1, $2, 'openai_compatible', '{}', $3)",
        provider_id,
        f"Allowance test {provider_id}",
        allowance,
    )
    model_ids = []
    for i in range(models):
        model_id = str(ULID())
        await conn.execute(
            "INSERT INTO models (id, model_provider_id, model_id, display_name) "
            "VALUES ($1, $2, $3, $4)",
            model_id,
            provider_id,
            f"allowance-model-{i}",
            f"Allowance model {i}",
        )
        model_ids.append(model_id)
    return provider_id, model_ids


async def _use(
    db_pool,
    model_id: str,
    tokens: int,
    when: datetime | None = None,
    kind=UsageEventKind.LLM,
):
    await UsageEventsRepository(db_pool).insert(
        UsageEvent(
            kind=kind,
            purpose="chat",
            provider_type="openai_compatible",
            model_id=model_id,
            model_name="m",
            input_tokens=tokens // 2,
            output_tokens=tokens - tokens // 2 - 2,
            cache_read_tokens=1,
            cache_creation_tokens=1,
            occurred_at=when,
        )
    )


def _ctx(model_id: str | None) -> UsageContext:
    return UsageContext(
        user_id=None,
        model_id=model_id,
        model_name="m",
        provider_type="openai_compatible",
        purpose=UsagePurpose.CHAT,
        chat_id=str(ULID()),
    )


@pytest.mark.asyncio
async def test_usage_counts_every_model_rolled_up_or_not(db_pool):
    async with db_pool.acquire() as conn:
        provider_id, (m1, m2) = await _seed_provider(conn, 1000, models=2)
    repo = TokenAllowanceRepository(db_pool)

    await _use(db_pool, m1, 100)
    await _use(db_pool, m2, 50)
    # Last month and embeddings don't count.
    await _use(db_pool, m1, 999, when=datetime.now(UTC) - timedelta(days=40))
    await _use(db_pool, m1, 999, kind=UsageEventKind.EMBEDDING)

    before = await repo.for_model(m2, TZ)
    assert before is not None
    assert before.provider_id == provider_id
    assert before.used == 150

    async with db_pool.acquire() as conn:
        while await roll_up_batch(conn, 1000, TZ):
            pass
    await _use(db_pool, m1, 25)

    after = await repo.for_model(m1, TZ)
    assert after is not None
    assert after.used == 175
    assert not after.exhausted
    assert provider_id in {a.provider_id for a in await repo.list_limited(TZ)}


@pytest.mark.asyncio
async def test_provider_without_allowance_is_never_limited(db_pool):
    async with db_pool.acquire() as conn:
        provider_id, (model_id,) = await _seed_provider(conn, None)
    await _use(db_pool, model_id, 10_000)
    repo = TokenAllowanceRepository(db_pool)
    assert await repo.for_model(model_id, TZ) is None
    assert provider_id not in {a.provider_id for a in await repo.list_limited(TZ)}
    assert await TokenAllowanceGate(repo, TZ, cache_seconds=0).check(model_id) is None


@pytest.mark.asyncio
async def test_gate_blocks_once_the_allowance_is_used(db_pool, monkeypatch):
    async with db_pool.acquire() as conn:
        _, (model_id,) = await _seed_provider(conn, 100)
    gate = TokenAllowanceGate(TokenAllowanceRepository(db_pool), TZ, cache_seconds=0)
    monkeypatch.setattr("services.token_allowance.token_allowance_gate", gate)

    await _use(db_pool, model_id, 99)
    await enforce_usage_gates(_ctx(model_id))

    await _use(db_pool, model_id, 1)
    with pytest.raises(UsageDeniedError) as exc_info:
        await enforce_usage_gates(_ctx(model_id))
    decision = exc_info.value.decision
    assert decision.scope == ALLOWANCE_SCOPE
    assert "monthly token allowance" in decision.reason
    assert decision.resets_at == next_month_start(datetime.now(UTC), TZ)

    # A call with no model row, such as an embedding, is never blocked here.
    await enforce_usage_gates(_ctx(None))


@pytest.mark.asyncio
async def test_zero_allowance_blocks_at_once(db_pool):
    async with db_pool.acquire() as conn:
        _, (model_id,) = await _seed_provider(conn, 0)
    gate = TokenAllowanceGate(TokenAllowanceRepository(db_pool), TZ, cache_seconds=0)
    assert await gate.check(model_id) is not None


@pytest.mark.asyncio
async def test_gate_fails_open_when_the_database_errors():
    class Broken(TokenAllowanceRepository):
        async def for_model(self, model_id, time_zone):
            raise RuntimeError("down")

    assert await TokenAllowanceGate(Broken(), TZ).check(str(ULID())) is None


@pytest.mark.asyncio
async def test_is_limited_only_for_a_provider_with_an_allowance(db_pool):
    async with db_pool.acquire() as conn:
        _, (limited_model,) = await _seed_provider(conn, 1000)
        _, (free_model,) = await _seed_provider(conn, None)
    gate = TokenAllowanceGate(TokenAllowanceRepository(db_pool), TZ)
    assert await gate.is_limited(limited_model)
    assert not await gate.is_limited(free_model)


def test_next_month_start_follows_the_time_zone():
    now = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
    assert next_month_start(now, "UTC") == datetime(2027, 1, 1, tzinfo=UTC)
    # Already January 1 in Kolkata.
    kolkata = next_month_start(now, "Asia/Kolkata")
    assert (kolkata.year, kolkata.month) == (2027, 2)
