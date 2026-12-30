"""The migration that turns agents into scheduled tasks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from ulid import ULID

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

MIGRATION = (
    Path(__file__).resolve().parents[4]
    / "services/migrations/142_move_agents_to_scheduled_tasks.sql"
)


@pytest.fixture
async def conn(admin_transaction):
    await admin_transaction.execute("DELETE FROM agents")
    return admin_transaction


async def add_user(conn) -> str:
    user_id = str(ULID())
    await conn.execute(
        "INSERT INTO users (id, email, password_hash) VALUES ($1, $2, 'placeholder')",
        user_id,
        f"{user_id}@example.com",
    )
    return user_id


async def add_agent(
    conn,
    user_id: str,
    *,
    schedule: tuple[str, str] = ("cron", "30 8 * * 1"),
    agent_type: str = "user",
    enabled: bool = True,
    deleted: bool = False,
    age: timedelta = timedelta(days=1),
) -> str:
    agent_id = str(ULID())
    await conn.execute(
        """
        INSERT INTO agents (id, user_id, name, instructions, agent_type, schedule_type,
                            schedule_value, is_enabled, is_deleted, created_at)
        VALUES ($1, $2, 'Weekly digest', 'Sum up the week.', $3, $4, $5, $6, $7, $8)
        """,
        agent_id,
        user_id,
        agent_type,
        *schedule,
        enabled,
        deleted,
        datetime.now(UTC) - age,
    )
    return agent_id


async def migrate(conn) -> None:
    await conn.execute(MIGRATION.read_text())


async def status(conn, task_id: str) -> str | None:
    return await conn.fetchval(
        "SELECT status FROM scheduled_tasks WHERE id = $1", task_id
    )


async def test_an_agent_becomes_a_task_of_its_owner(conn):
    user_id = await add_user(conn)
    agent_id = await add_agent(conn, user_id)

    await migrate(conn)

    task = await conn.fetchrow("SELECT * FROM scheduled_tasks WHERE id = $1", agent_id)
    assert (task["user_id"], task["name"], task["instructions"]) == (
        user_id,
        "Weekly digest",
        "Sum up the week.",
    )
    assert (task["cron"], task["timezone"]) == ("30 8 * * 1", "UTC")
    assert (task["status"], task["email_when"]) == ("active", "attention")
    assert task["next_run_at"] is None


async def test_which_agents_stay_on(conn):
    user_id = await add_user(conn)
    old = timedelta(days=90)
    off = await add_agent(conn, user_id, enabled=False)
    org = await add_agent(conn, user_id, agent_type="org")
    deleted = await add_agent(conn, user_id, deleted=True)
    dormant = await add_agent(conn, user_id, age=old)
    running = await add_agent(conn, user_id, age=old)
    run_id = str(ULID())
    await conn.execute(
        "INSERT INTO agent_runs (id, agent_id, status) VALUES ($1, $2, 'pending')",
        run_id,
        running,
    )

    await migrate(conn)

    assert await status(conn, off) == "paused"
    assert await status(conn, org) == "paused"
    assert await status(conn, deleted) is None
    assert await status(conn, dormant) == "paused"
    assert await status(conn, running) == "active"
    assert (
        await conn.fetchval("SELECT status FROM agent_runs WHERE id = $1", run_id)
        == "failed"
    )


async def test_nobody_gets_more_active_tasks_than_allowed(conn):
    user_id = await add_user(conn)
    for _ in range(22):
        await add_agent(conn, user_id)

    await migrate(conn)

    counts = await conn.fetch(
        "SELECT status, count(*) FROM scheduled_tasks WHERE user_id = $1 GROUP BY 1",
        user_id,
    )
    assert dict(counts) == {"active": 20, "paused": 2}


@pytest.mark.parametrize(
    ("schedule", "cron", "expected_status"),
    [
        (("interval", "60"), "0 * * * *", "active"),
        (("interval", "3600"), "0 * * * *", "active"),
        (("interval", "18000"), "0 */6 * * *", "active"),
        (("interval", "21600"), "0 */6 * * *", "active"),
        (("interval", "86400"), "0 9 * * *", "active"),
        (("interval", "259200"), "0 9 */3 * *", "active"),
        (("interval", "604800"), "0 9 * * 1", "active"),
        (("cron", "*/15 9 * * 1-5"), "0 9 * * 1-5", "active"),
        (("cron", " 5  9 * * * "), "5 9 * * *", "active"),
        (("cron", "@daily"), "0 9 * * *", "paused"),
        (("cron", "0 0 9 * * *"), "0 9 * * *", "paused"),
        (("interval", "soon"), "0 9 * * *", "paused"),
    ],
)
async def test_schedules(conn, schedule, cron, expected_status):
    agent_id = await add_agent(conn, await add_user(conn), schedule=schedule)

    await migrate(conn)

    task = await conn.fetchrow(
        "SELECT cron, status FROM scheduled_tasks WHERE id = $1", agent_id
    )
    assert tuple(task) == (cron, expected_status)
