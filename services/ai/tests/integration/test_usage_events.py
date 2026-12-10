"""Integration tests for the token_usage_events ledger table."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import asyncpg
import pytest
from ulid import ULID

from db.usage import UsageRepository, UsageSummary
from db.usage_events import UsageEvent, UsageEventKind, UsageEventsRepository
from db.usage_rollup import (
    delete_rolled_up_events,
    expire_totals,
    roll_up_batch,
    usage_rows_sql,
)

pytestmark = pytest.mark.integration

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations"


def _migration_sql(pattern: str) -> str:
    [migration] = MIGRATIONS_DIR.glob(pattern)
    return migration.read_text()


def _backfill_sql() -> str:
    """The migration's model_usage copy, run again here against seeded rows."""
    sql = _migration_sql("*_create_token_usage_tables.sql")
    return sql[
        sql.index("INSERT INTO token_usage_events") : sql.index(
            "-- Usage totals at three grains"
        )
    ]


async def _seed_model(conn) -> str:
    provider_id = str(ULID())
    await conn.execute(
        "INSERT INTO model_providers (id, name, provider_type, config) VALUES ($1, $2, $3, $4)",
        provider_id,
        "Ledger Test Provider",
        "anthropic",
        "{}",
    )
    model_id = str(ULID())
    await conn.execute(
        "INSERT INTO models (id, model_provider_id, model_id, display_name, is_default) "
        "VALUES ($1, $2, $3, $4, $5)",
        model_id,
        provider_id,
        "ledger-test-model",
        "Ledger Test Model",
        False,
    )
    return model_id


@pytest.mark.asyncio
async def test_insert_round_trips_every_column(db_pool):
    event = UsageEvent(
        kind=UsageEventKind.LLM,
        purpose="chat",
        provider_type="anthropic",
        user_id=str(ULID()),
        chat_id=str(ULID()),
        agent_id=str(ULID()),
        agent_run_id=str(ULID()),
        model_id=str(ULID()),
        model_name="some-model",
        input_tokens=3_000_000_000,
        output_tokens=20,
        cache_read_tokens=30,
        cache_creation_tokens=40,
        latency_ms=1234,
    )
    await UsageEventsRepository(db_pool).insert(event)

    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM token_usage_events WHERE id = $1", event.id
        )
        await conn.execute("DELETE FROM token_usage_events WHERE id = $1", event.id)

    assert row is not None
    assert row["occurred_at"] is not None
    assert row["kind"] == "llm"
    assert row["purpose"] == "chat"
    assert row["user_id"] == event.user_id
    assert row["chat_id"] == event.chat_id
    assert row["agent_id"] == event.agent_id
    assert row["agent_run_id"] == event.agent_run_id
    assert row["model_id"] == event.model_id
    assert row["model_name"] == "some-model"
    assert row["provider_type"] == "anthropic"
    assert row["input_tokens"] == 3_000_000_000
    assert row["output_tokens"] == 20
    assert row["cache_read_tokens"] == 30
    assert row["cache_creation_tokens"] == 40
    assert row["request_count"] == 1
    assert row["latency_ms"] == 1234
    assert row["team_id"] is None
    assert row["cost_cents"] is None
    assert row["price_id"] is None


@pytest.mark.asyncio
async def test_insert_stores_cost_when_given(db_pool):
    event = UsageEvent(
        kind=UsageEventKind.LLM,
        purpose="chat",
        provider_type="anthropic",
        cost_cents=Decimal("0.012345"),
        price_id=str(ULID()),
    )
    await UsageEventsRepository(db_pool).insert(event)
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM token_usage_events WHERE id = $1", event.id
        )
        await conn.execute("DELETE FROM token_usage_events WHERE id = $1", event.id)
    assert row["cost_cents"] == Decimal("0.012345")
    assert row["price_id"] == event.price_id


@pytest.mark.asyncio
async def test_backfill_copies_model_usage_rows_unrolled(db_session):
    conn = db_session
    # model_usage is dropped by the same migration; recreate it from its own
    # migration inside this rolled-back transaction to seed the copy.
    await conn.execute(_migration_sql("080_create_model_usage_table.sql"))
    model_id = await _seed_model(conn)
    user_id = str(ULID())
    await conn.execute(
        "INSERT INTO users (id, email, password_hash) VALUES ($1, $2, $3)",
        user_id,
        f"ledger-{user_id}@example.com",
        "hashed_password_placeholder",
    )
    agent_id = str(ULID())
    await conn.execute(
        """INSERT INTO agents (id, user_id, name, instructions, schedule_type,
                               schedule_value)
           VALUES ($1, $2, 'Ledger Agent', 'Test', 'interval', '60')""",
        agent_id,
        user_id,
    )
    # run_a still exists, so its rows get the agent's id. run_b was deleted.
    run_a, run_b = str(ULID()), str(ULID())
    await conn.execute(
        "INSERT INTO agent_runs (id, agent_id) VALUES ($1, $2)", run_a, agent_id
    )
    seeded = [
        (run_a, "agent_run", 100, 50, 10, 5, 3),
        (run_a, "agent_summary", 20, 7, 0, 0, 1),
        (run_b, "compaction", 2_000, 300, 40, 25, 4),
    ]
    for run_id, purpose, inp, out, cread, ccreate, calls in seeded:
        await conn.execute(
            """INSERT INTO model_usage (
                   id, user_id, model_id, model_name, provider_type, purpose,
                   input_tokens, output_tokens, cache_read_tokens,
                   cache_creation_tokens, agent_run_id, call_count, created_at
               )
               VALUES ($1, NULL, $2, 'ledger-test-model', 'anthropic', $3,
                       $4, $5, $6, $7, $8, $9, NOW() - INTERVAL '30 days')""",
            str(ULID()),
            model_id,
            purpose,
            inp,
            out,
            cread,
            ccreate,
            run_id,
            calls,
        )

    await conn.execute(_backfill_sql())

    totals_query = """
        SELECT SUM(input_tokens) AS input_tokens,
               SUM(output_tokens) AS output_tokens,
               SUM(cache_read_tokens) AS cache_read_tokens,
               SUM(cache_creation_tokens) AS cache_creation_tokens,
               SUM({count_column}) AS calls,
               COUNT(*) AS row_count
        FROM {table}
        WHERE agent_run_id = ANY($1::text[])
    """
    runs = [run_a, run_b]
    source = await conn.fetchrow(
        totals_query.format(table="model_usage", count_column="call_count"), runs
    )
    ledger = await conn.fetchrow(
        totals_query.format(table="token_usage_events", count_column="request_count"),
        runs,
    )
    assert dict(ledger) == dict(source)
    assert ledger["row_count"] == 3

    rows = await conn.fetch(
        """SELECT e.kind, e.cost_cents, e.team_id, e.agent_id, e.agent_run_id,
                  e.rolled_up_at,
                  e.occurred_at = u.created_at AS same_time
           FROM token_usage_events e JOIN model_usage u ON u.id = e.id
           WHERE e.agent_run_id = ANY($1::text[])""",
        runs,
    )
    assert len(rows) == 3
    for row in rows:
        assert row["kind"] == "llm"
        assert row["cost_cents"] is None
        assert row["team_id"] is None
        assert row["rolled_up_at"] is None, "backfilled rows wait for the rollup job"
        expected_agent_id = agent_id if row["agent_run_id"] == run_a else None
        assert row["agent_id"] == expected_agent_id
        assert row["same_time"]


# ---------------------------------------------------------------------------
# Rollup
# ---------------------------------------------------------------------------


def _event(
    user_id: str, occurred_at: datetime, input_tokens: int, **extra
) -> UsageEvent:
    return UsageEvent(
        kind=UsageEventKind.LLM,
        purpose="chat",
        provider_type="anthropic",
        user_id=user_id,
        model_name="rollup-model",
        input_tokens=input_tokens,
        output_tokens=1,
        occurred_at=occurred_at,
        **extra,
    )


async def _roll_up_all(pool, time_zone: str = "UTC", batch_size: int = 10_000) -> None:
    async with pool.acquire() as conn:
        while await roll_up_batch(conn, batch_size, time_zone):
            pass


async def _totals(pool, grain: str, user_id: str) -> dict:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT bucket, input_tokens, request_count FROM token_usage_rollups "
            "WHERE grain = $1 AND user_id = $2",
            grain,
            user_id,
        )
    return {r["bucket"]: (r["input_tokens"], r["request_count"]) for r in rows}


@pytest.fixture
async def rollup_user(db_pool):
    user_id = str(ULID())
    yield user_id
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM token_usage_events WHERE user_id = $1", user_id)
        await conn.execute(
            "DELETE FROM token_usage_rollups WHERE user_id = $1", user_id
        )


@pytest.mark.asyncio
async def test_rollup_adds_each_row_to_every_tier_once(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    # In New York (UTC-4 in March 2026), 02:30 UTC on Mar 11 is still Mar 10.
    await repo.insert(
        _event(rollup_user, datetime(2026, 3, 10, 10, 15, tzinfo=UTC), 100)
    )
    await repo.insert(
        _event(rollup_user, datetime(2026, 3, 10, 10, 35, tzinfo=UTC), 50)
    )
    await repo.insert(_event(rollup_user, datetime(2026, 3, 11, 2, 30, tzinfo=UTC), 7))

    await _roll_up_all(db_pool, "America/New_York")
    # A second pass finds nothing new and must not add anything again.
    await _roll_up_all(db_pool, "America/New_York")

    assert await _totals(db_pool, "hour", rollup_user) == {
        datetime(2026, 3, 10, 10, tzinfo=UTC): (150, 2),
        datetime(2026, 3, 11, 2, tzinfo=UTC): (7, 1),
    }
    # Buckets start at local midnight: 04:00 UTC on Mar 10 (EDT), and 05:00 UTC
    # on Mar 1, which was still EST.
    assert await _totals(db_pool, "day", rollup_user) == {
        datetime(2026, 3, 10, 4, tzinfo=UTC): (157, 3)
    }
    assert await _totals(db_pool, "month", rollup_user) == {
        datetime(2026, 3, 1, 5, tzinfo=UTC): (157, 3)
    }

    async with db_pool.acquire() as conn:
        unrolled = await conn.fetchval(
            "SELECT COUNT(*) FROM token_usage_events WHERE user_id = $1 AND rolled_up_at IS NULL",
            rollup_user,
        )
    assert unrolled == 0


@pytest.mark.asyncio
async def test_rollup_keeps_agents_apart_and_counts_unpriced_requests(
    db_pool, rollup_user
):
    repo = UsageEventsRepository(db_pool)
    at = datetime(2026, 5, 4, 8, tzinfo=UTC)
    agent_a, agent_b = str(ULID()), str(ULID())
    await repo.insert(
        _event(rollup_user, at, 1, agent_id=agent_a, cost_cents=Decimal("0.25"))
    )
    await repo.insert(_event(rollup_user, at, 2, agent_id=agent_a, request_count=2))
    await repo.insert(
        _event(rollup_user, at, 4, agent_id=agent_b, cost_cents=Decimal("0.5"))
    )
    await _roll_up_all(db_pool)
    # A second batch for agent_a adds into the same total.
    await repo.insert(
        _event(rollup_user, at, 8, agent_id=agent_a, cost_cents=Decimal("1"))
    )
    await _roll_up_all(db_pool)

    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT agent_id, input_tokens, request_count, cost_cents, unpriced_request_count "
            "FROM token_usage_rollups WHERE grain = 'day' AND user_id = $1",
            rollup_user,
        )
    assert {r["agent_id"]: tuple(r)[1:] for r in rows} == {
        agent_a: (11, 4, Decimal("1.25"), 2),
        agent_b: (4, 1, Decimal("0.5"), 0),
    }


@pytest.mark.asyncio
async def test_usage_rows_sql_reads_totals_and_unrolled_rows_once(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    at = datetime(2026, 6, 1, 12, tzinfo=UTC)
    await repo.insert(_event(rollup_user, at, 10, cost_cents=Decimal("0.1")))
    await _roll_up_all(db_pool)
    await repo.insert(_event(rollup_user, at + timedelta(hours=1), 20))

    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            WITH usage AS ({usage_rows_sql("hour")})
            SELECT bucket, SUM(input_tokens) AS tokens, SUM(cost_cents) AS cost,
                   SUM(unpriced_request_count) AS unpriced
            FROM usage WHERE user_id = $1 GROUP BY bucket ORDER BY bucket
            """,
            rollup_user,
        )
    assert [tuple(r) for r in rows] == [
        (at, 10, Decimal("0.1"), 0),
        (at + timedelta(hours=1), 20, Decimal("0"), 1),
    ]


@pytest.mark.asyncio
async def test_failed_rollup_keeps_rows_unrolled_and_totals_unchanged(db_session):
    conn = db_session
    user_id = str(ULID())
    event = _event(user_id, datetime(2026, 3, 10, 10, 15, tzinfo=UTC), 100)
    await conn.execute(
        "INSERT INTO token_usage_events (id, occurred_at, kind, purpose, user_id, provider_type, "
        "input_tokens) VALUES ($1, $2, 'llm', 'chat', $3, 'anthropic', 100)",
        event.id,
        event.occurred_at,
        user_id,
    )
    # Make the month total fail after the hour and day totals are written.
    await conn.execute(
        "ALTER TABLE token_usage_rollups ADD CONSTRAINT usage_rollups_test_fail "
        "CHECK (grain <> 'month' OR input_tokens < 0) NOT VALID"
    )

    with pytest.raises(asyncpg.CheckViolationError):
        await roll_up_batch(conn, 10_000, "UTC")

    assert (
        await conn.fetchval(
            "SELECT rolled_up_at FROM token_usage_events WHERE id = $1", event.id
        )
        is None
    )
    assert (
        await conn.fetchval(
            "SELECT COUNT(*) FROM token_usage_rollups WHERE user_id = $1", user_id
        )
        == 0
    )


@pytest.mark.asyncio
async def test_concurrent_runners_count_each_row_once(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    hour = datetime(2026, 4, 2, 9, tzinfo=UTC)
    for i in range(50):
        await repo.insert(_event(rollup_user, hour + timedelta(seconds=i), 1))

    async def runner() -> None:
        async with db_pool.acquire() as conn:
            idle = 0
            while idle < 3:
                rolled = await roll_up_batch(conn, 7, "UTC")
                if rolled is None:
                    await asyncio.sleep(0.01)
                elif rolled == 0:
                    idle += 1
                else:
                    idle = 0

    await asyncio.gather(*(runner() for _ in range(4)))

    assert await _totals(db_pool, "hour", rollup_user) == {hour: (50, 50)}
    assert await _totals(db_pool, "month", rollup_user) == {
        datetime(2026, 4, 1, tzinfo=UTC): (50, 50)
    }


@pytest.mark.asyncio
async def test_late_row_is_added_to_its_own_hour(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    await repo.insert(_event(rollup_user, now, 10))
    await _roll_up_all(db_pool)

    three_days_ago = now - timedelta(days=3)
    await repo.insert(_event(rollup_user, three_days_ago + timedelta(minutes=5), 4))
    await _roll_up_all(db_pool)

    assert await _totals(db_pool, "hour", rollup_user) == {
        now: (10, 1),
        three_days_ago: (4, 1),
    }


@pytest.mark.asyncio
async def test_raw_delete_keeps_unrolled_and_recent_rows(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    now = datetime.now(UTC)
    old_rolled = _event(rollup_user, now - timedelta(days=10), 1)
    recent_rolled = _event(rollup_user, now - timedelta(days=1), 1)
    await repo.insert(old_rolled)
    await repo.insert(recent_rolled)
    await _roll_up_all(db_pool)
    old_unrolled = _event(rollup_user, now - timedelta(days=10), 1)
    await repo.insert(old_unrolled)

    async with db_pool.acquire() as conn:
        await delete_rolled_up_events(conn, now - timedelta(days=7), 10_000)
        left = {
            r["id"]
            for r in await conn.fetch(
                "SELECT id FROM token_usage_events WHERE user_id = $1", rollup_user
            )
        }
    assert left == {recent_rolled.id, old_unrolled.id}


@pytest.mark.asyncio
async def test_expire_totals_only_removes_old_buckets(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    await repo.insert(_event(rollup_user, now - timedelta(days=100), 3))
    await repo.insert(_event(rollup_user, now, 5))
    await _roll_up_all(db_pool)

    async with db_pool.acquire() as conn:
        await expire_totals(conn, "hour", now - timedelta(days=90), 10_000)

    assert await _totals(db_pool, "hour", rollup_user) == {now: (5, 1)}
    # The expired hour's tokens still count in the daily and monthly totals.
    daily = await _totals(db_pool, "day", rollup_user)
    assert sum(tokens for tokens, _ in daily.values()) == 8


@pytest.mark.asyncio
async def test_summary_counts_rolled_and_unrolled_rows_once(db_pool, rollup_user):
    repo = UsageEventsRepository(db_pool)
    now = datetime.now(UTC)
    await repo.insert(_event(rollup_user, now, 100, request_count=1))
    await repo.insert(_event(rollup_user, now, 200, request_count=3))
    await _roll_up_all(db_pool)
    await repo.insert(_event(rollup_user, now, 1, request_count=1))

    summary = await UsageRepository(db_pool).get_summary(
        "UTC", days=1, user_id=rollup_user
    )

    assert summary == [
        UsageSummary(
            model_name="rollup-model",
            provider_type="anthropic",
            purpose="chat",
            call_count=5,
            total_input_tokens=301,
            total_output_tokens=3,
            total_cache_read_tokens=0,
            total_cache_creation_tokens=0,
            cache_hit_rate=0.0,
        )
    ]


@pytest.mark.asyncio
async def test_summary_cache_hit_rate_counts_rolled_and_unrolled_rows(
    db_pool, rollup_user
):
    repo = UsageEventsRepository(db_pool)
    now = datetime.now(UTC)
    await repo.insert(
        _event(rollup_user, now, 100, cache_read_tokens=600, cache_creation_tokens=100)
    )
    await _roll_up_all(db_pool)
    await repo.insert(_event(rollup_user, now, 50, cache_read_tokens=150))
    await repo.insert(
        UsageEvent(
            kind=UsageEventKind.LLM,
            purpose="chat",
            provider_type="bedrock",
            user_id=rollup_user,
            model_name="uncached-model",
            input_tokens=400,
            output_tokens=1,
            occurred_at=now,
        )
    )

    summary = await UsageRepository(db_pool).get_summary(
        "UTC", days=1, user_id=rollup_user
    )

    rates = {row.model_name: row.cache_hit_rate for row in summary}
    # (600 + 150) cache reads out of (100 + 50) + (600 + 150) + 100 input tokens.
    assert rates == {"rollup-model": 750 / 1000, "uncached-model": 0.0}


@pytest.mark.asyncio
async def test_summary_cache_hit_rate_is_none_without_input_tokens(
    db_pool, rollup_user
):
    await UsageEventsRepository(db_pool).insert(
        _event(rollup_user, datetime.now(UTC), 0)
    )

    summary = await UsageRepository(db_pool).get_summary(
        "UTC", days=1, user_id=rollup_user
    )

    assert [row.cache_hit_rate for row in summary] == [None]
