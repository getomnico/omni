"""Integration tests for the usage summary: the repository and GET /usage/summary."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from ulid import ULID

import db.connection
from db.usage import UsageRepository, UsageTotals
from db.usage_events import UsageEvent, UsageEventKind, UsageEventsRepository
from db.usage_rollup import delete_rolled_up_events, roll_up_batch
from routers.usage import router as usage_router

pytestmark = pytest.mark.integration

NEW_YORK = "America/New_York"


@dataclass(frozen=True)
class Seed:
    day: date
    kind: UsageEventKind
    model_name: str
    purpose: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    request_count: int


def _seed_event(user_id: str, seed: Seed, time_zone: str) -> UsageEvent:
    # Late evening local time: in New York this is already the next day in UTC,
    # so a day counted in UTC would land on the wrong date.
    local = datetime.combine(seed.day, time(22, 30), ZoneInfo(time_zone))
    return UsageEvent(
        kind=seed.kind,
        purpose=seed.purpose,
        provider_type="anthropic",
        user_id=user_id,
        model_name=seed.model_name,
        input_tokens=seed.input_tokens,
        output_tokens=seed.output_tokens,
        cache_read_tokens=seed.cache_read_tokens,
        cache_creation_tokens=seed.cache_creation_tokens,
        request_count=seed.request_count,
        occurred_at=local.astimezone(UTC),
    )


def _seeds(days: list[date], salt: int) -> list[Seed]:
    models = [
        (UsageEventKind.LLM, "model-a", "chat"),
        (UsageEventKind.LLM, "model-b", "title_generation"),
        (UsageEventKind.EMBEDDING, "embed-1", "embedding"),
    ]
    seeds = []
    for i, day in enumerate(days):
        kind, model, purpose = models[i % len(models)]
        seeds.append(
            Seed(
                day=day,
                kind=kind,
                model_name=model,
                purpose=purpose,
                input_tokens=100 * (i + 1) + salt,
                output_tokens=10 * (i + 1),
                cache_read_tokens=7 * i,
                cache_creation_tokens=3 * i,
                request_count=1 + i % 3,
            )
        )
    return seeds


def _sum(seeds: list[Seed]) -> tuple[int, int, int, int, int]:
    return (
        sum(s.request_count for s in seeds),
        sum(s.input_tokens for s in seeds),
        sum(s.output_tokens for s in seeds),
        sum(s.cache_read_tokens for s in seeds),
        sum(s.cache_creation_tokens for s in seeds),
    )


def _as_tuple(usage: UsageTotals) -> tuple[int, int, int, int, int]:
    return (
        usage.request_count,
        usage.input_tokens,
        usage.output_tokens,
        usage.cache_read_tokens,
        usage.cache_creation_tokens,
    )


async def _roll_up_all(pool, time_zone: str) -> None:
    async with pool.acquire() as conn:
        while await roll_up_batch(conn, 10_000, time_zone):
            pass


async def _direct_sql_sum(
    pool, time_zone: str, start: date, end: date, user_id: str | None
) -> tuple[int, int, int, int, int]:
    """Totals summed straight from the tables: daily totals plus raw rows the
    rollup job hasn't reached yet."""
    user_filter = "AND user_id = $4" if user_id else ""
    params: list[str | date] = [time_zone, start, end]
    if user_id:
        params.append(user_id)
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            SELECT SUM(request_count)::BIGINT, SUM(input_tokens)::BIGINT,
                   SUM(output_tokens)::BIGINT, SUM(cache_read_tokens)::BIGINT,
                   SUM(cache_creation_tokens)::BIGINT
            FROM (
                SELECT request_count, input_tokens, output_tokens,
                       cache_read_tokens, cache_creation_tokens
                FROM token_usage_rollups
                WHERE grain = 'day'
                  AND (bucket AT TIME ZONE $1)::date BETWEEN $2 AND $3 {user_filter}
                UNION ALL
                SELECT request_count, input_tokens, output_tokens,
                       cache_read_tokens, cache_creation_tokens
                FROM token_usage_events
                WHERE rolled_up_at IS NULL
                  AND (occurred_at AT TIME ZONE $1)::date BETWEEN $2 AND $3 {user_filter}
            ) t
            """,
            *params,
        )
    return tuple(row)


@pytest.fixture
async def usage_users(db_pool):
    users = [str(ULID()), str(ULID())]
    yield users
    async with db_pool.acquire() as conn:
        for table in ("token_usage_events", "token_usage_rollups"):
            await conn.execute(
                f"DELETE FROM {table} WHERE user_id = ANY($1::text[])", users
            )


@pytest.mark.asyncio
async def test_summary_over_three_weeks_matches_rolled_and_unrolled_rows(
    db_pool, usage_users
):
    user, other_user = usage_users
    events = UsageEventsRepository(db_pool)
    today = datetime.now(ZoneInfo(NEW_YORK)).date()
    start = today - timedelta(days=20)

    # Three weeks of usage, rolled up, with raw rows older than a week deleted
    # the way the rollup job does it. Only the daily totals still hold those.
    rolled = _seeds([start + timedelta(days=i) for i in range(21)], salt=0)
    for seed in rolled:
        await events.insert(_seed_event(user, seed, NEW_YORK))
    await _roll_up_all(db_pool, NEW_YORK)
    async with db_pool.acquire() as conn:
        await delete_rolled_up_events(
            conn, datetime.now(UTC) - timedelta(days=7), 10_000
        )
        assert await conn.fetchval(
            "SELECT COUNT(*) FROM token_usage_events WHERE user_id = $1", user
        ) < len(rolled)

    # Recent usage the rollup job hasn't reached yet.
    unrolled = _seeds([today - timedelta(days=i % 3) for i in range(5)], salt=5)
    for seed in unrolled:
        await events.insert(_seed_event(user, seed, NEW_YORK))
    # Someone else's usage and usage outside the range must not be counted.
    for seed in _seeds([today, start], salt=9):
        await events.insert(_seed_event(other_user, seed, NEW_YORK))
    for seed in _seeds([start - timedelta(days=1)], salt=11):
        await events.insert(_seed_event(user, seed, NEW_YORK))

    summary = await UsageRepository(db_pool).get_summary(
        NEW_YORK, start, today, user_id=user
    )

    seeded = rolled + unrolled
    assert _as_tuple(summary.totals) == _sum(seeded)
    assert _as_tuple(summary.totals) == await _direct_sql_sum(
        db_pool, NEW_YORK, start, today, user
    )

    by_day: dict[date, list[Seed]] = defaultdict(list)
    for seed in seeded:
        by_day[seed.day].append(seed)
    assert [d.day for d in summary.daily] == [
        start + timedelta(days=i) for i in range(21)
    ]
    assert {d.day: _as_tuple(d.usage) for d in summary.daily} == {
        day: _sum(by_day[day]) for day in by_day
    }

    by_model: dict[tuple[str, str], list[Seed]] = defaultdict(list)
    by_purpose: dict[str, list[Seed]] = defaultdict(list)
    for seed in seeded:
        by_model[(seed.kind.value, seed.model_name)].append(seed)
        by_purpose[seed.purpose].append(seed)
    assert {(m.kind, m.model_name): _as_tuple(m.usage) for m in summary.by_model} == {
        key: _sum(seeds) for key, seeds in by_model.items()
    }
    assert {p.purpose: _as_tuple(p.usage) for p in summary.by_purpose} == {
        key: _sum(seeds) for key, seeds in by_purpose.items()
    }
    totals = [m.usage.total_tokens() for m in summary.by_model]
    assert totals == sorted(totals, reverse=True)


@pytest.mark.asyncio
async def test_summary_without_user_is_the_org_total(db_pool, usage_users):
    # A range in the past that no other test writes to, so the org total is
    # only these two users.
    day = date(2025, 2, 3)
    events = UsageEventsRepository(db_pool)
    first = _seeds([day, day], salt=1)
    second = _seeds([day], salt=2)
    for seed in first:
        await events.insert(_seed_event(usage_users[0], seed, "UTC"))
    for seed in second:
        await events.insert(_seed_event(usage_users[1], seed, "UTC"))
    await _roll_up_all(db_pool, "UTC")
    for seed in _seeds([day], salt=3):
        await events.insert(_seed_event(usage_users[1], seed, "UTC"))
        second.append(seed)

    repo = UsageRepository(db_pool)
    org = await repo.get_summary("UTC", day, day)
    mine = await repo.get_summary("UTC", day, day, user_id=usage_users[0])

    assert _as_tuple(org.totals) == _sum(first + second)
    assert _as_tuple(org.totals) == await _direct_sql_sum(
        db_pool, "UTC", day, day, None
    )
    assert _as_tuple(mine.totals) == _sum(first)


@pytest.mark.asyncio
async def test_summary_cache_hit_rate_counts_rolled_and_unrolled_rows(
    db_pool, usage_users
):
    user = usage_users[0]
    events = UsageEventsRepository(db_pool)
    now = datetime.now(UTC)

    def event(model: str, input_tokens: int, cache_read: int, cache_write: int):
        return UsageEvent(
            kind=UsageEventKind.LLM,
            purpose="chat",
            provider_type="anthropic",
            user_id=user,
            model_name=model,
            input_tokens=input_tokens,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_write,
            occurred_at=now,
        )

    await events.insert(event("cached-model", 100, 600, 100))
    await _roll_up_all(db_pool, "UTC")
    await events.insert(event("cached-model", 50, 150, 0))
    await events.insert(event("uncached-model", 400, 0, 0))
    await events.insert(event("empty-model", 0, 0, 0))

    today = now.date()
    summary = await UsageRepository(db_pool).get_summary(
        "UTC", today, today, user_id=user
    )

    rates = {m.model_name: m.usage.cache_hit_rate for m in summary.by_model}
    # (600 + 150) cache reads out of (100 + 50) + (600 + 150) + 100 input tokens.
    assert rates == {
        "cached-model": 750 / 1000,
        "uncached-model": 0.0,
        "empty-model": None,
    }
    assert summary.totals.cache_hit_rate == 750 / 1400


@pytest.mark.asyncio
async def test_summary_fills_days_without_usage(db_pool, usage_users):
    start = date(2025, 3, 1)
    summary = await UsageRepository(db_pool).get_summary(
        "UTC", start, start + timedelta(days=2), user_id=usage_users[0]
    )
    assert [d.day for d in summary.daily] == [
        start,
        start + timedelta(days=1),
        start + timedelta(days=2),
    ]
    assert all(d.usage == UsageTotals.zero() for d in summary.daily)
    assert summary.totals == UsageTotals.zero()
    assert summary.by_model == []


@pytest.fixture
async def usage_client(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    app = FastAPI()
    app.include_router(usage_router)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.mark.asyncio
async def test_endpoint_defaults_to_last_30_days_without_cost(
    usage_client, usage_users
):
    response = await usage_client.get(
        "/usage/summary", params={"user_id": usage_users[0]}
    )
    assert response.status_code == 200
    body = response.json()
    assert len(body["daily"]) == 30
    assert body["daily"][-1]["day"] == body["end"]
    assert set(body) == {
        "time_zone",
        "start",
        "end",
        "totals",
        "by_model",
        "by_purpose",
        "daily",
    }
    assert "cost" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-01-10", "end": "2026-01-09"},
        {"start": "2025-01-01", "end": "2026-06-01"},
        {"start": "2000-01-01", "end": "2000-01-02"},
        {"start": "2026-01-01", "days": "7"},
        {"days": "0"},
        {"days": "400"},
    ],
)
async def test_endpoint_rejects_bad_ranges(usage_client, params):
    response = await usage_client.get("/usage/summary", params=params)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_endpoint_counts_days_back_from_end(usage_client, usage_users):
    response = await usage_client.get(
        "/usage/summary",
        params={"user_id": usage_users[0], "end": "2026-03-10", "days": "7"},
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["start"], body["end"]) == ("2026-03-04", "2026-03-10")
    assert len(body["daily"]) == 7
