"""Integration tests for the /scheduled-tasks endpoints against ParadeDB."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from ulid import ULID

import db.connection
from db import UsersRepository
from routers.scheduled_tasks import router
from scheduled_tasks.models import Once, Recurring, RunStatus, TaskStatus
from scheduled_tasks.repository import (
    MAX_ACTIVE_TASKS,
    ScheduledTaskRunsRepository,
    ScheduledTasksRepository,
)
from state import AppState

pytestmark = pytest.mark.integration

WEEKDAYS = {"cron": "0 8 * * 1-5", "timezone": "America/New_York"}


@pytest.fixture
async def client(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    app = FastAPI()
    app.state = AppState()
    app.include_router(router)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


@pytest.fixture
async def headers(db_pool) -> dict[str, str]:
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Task Owner",
    )
    return {"x-user-id": user.id}


async def _create(client, headers, schedule=WEEKDAYS):
    return await client.post(
        "/scheduled-tasks",
        json={
            "name": " Morning  brief ",
            "instructions": "Summarise what's new.",
            "schedule": schedule,
        },
        headers=headers,
    )


async def _created_id(client, headers, schedule=WEEKDAYS) -> str:
    response = await _create(client, headers, schedule)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _patch(client, headers, task_id: str, body: dict):
    return await client.patch(f"/scheduled-tasks/{task_id}", json=body, headers=headers)


async def test_create(client, headers):
    task = await ScheduledTasksRepository().get(await _created_id(client, headers))
    assert task.name == "Morning brief"
    assert task.schedule == Recurring("0 8 * * 1-5", "America/New_York")
    assert task.next_run_at > datetime.now(UTC)


async def test_one_time_is_read_in_the_time_zone(client, headers):
    schedule = {"local_time": "2099-01-05T10:00", "timezone": "Asia/Kolkata"}
    task_id = await _created_id(client, headers, schedule)
    task = await ScheduledTasksRepository().get(task_id)
    assert task.schedule == Once(
        datetime(2099, 1, 5, 4, 30, tzinfo=UTC), "Asia/Kolkata"
    )


@pytest.mark.parametrize(
    "schedule",
    [
        {"cron": "*/30 * * * *", "timezone": "UTC"},
        {"cron": "0,30 9 * * *", "timezone": "UTC"},
        {"cron": "* * * * *", "timezone": "UTC"},
        {"cron": "0 0 9 * * *", "timezone": "UTC"},
        {"cron": "@daily", "timezone": "UTC"},
        {"cron": "nonsense a b c d", "timezone": "UTC"},
        {"cron": "0 8 30 2 *", "timezone": "UTC"},
        {"cron": "0 8 * * *", "timezone": "Mars/Olympus"},
        {"cron": "0 8 * * *", "timezone": "../etc/passwd"},
        {"local_time": "2020-01-05T10:00", "timezone": "UTC"},
        {"timezone": "UTC"},
    ],
)
async def test_schedules_that_are_refused(client, headers, schedule):
    response = await _create(client, headers, schedule)
    assert response.status_code == 400, response.text


async def test_active_tasks_are_limited(client, headers):
    first = await _created_id(client, headers)
    for _ in range(MAX_ACTIVE_TASKS - 1):
        await _created_id(client, headers)
    assert (await _create(client, headers)).status_code == 409

    # The limit doesn't get in the way of changing a task that already counts.
    assert (await _patch(client, headers, first, {"name": "New"})).status_code == 200
    assert (
        await _patch(client, headers, first, {"schedule": WEEKDAYS})
    ).status_code == 200

    await _patch(client, headers, first, {"status": "paused"})
    await _created_id(client, headers)
    response = await _patch(client, headers, first, {"status": "active"})
    assert response.status_code == 409


async def test_resuming_starts_from_the_next_time(client, headers, db_pool):
    task_id = await _created_id(client, headers)
    await db_pool.execute(
        """
        UPDATE scheduled_tasks SET status = 'paused', consecutive_failures = 5,
            next_run_at = NOW() - INTERVAL '3 days'
        WHERE id = $1
        """,
        task_id,
    )
    await _patch(client, headers, task_id, {"status": "active"})
    task = await ScheduledTasksRepository().get(task_id)
    assert (task.status, task.consecutive_failures) == (TaskStatus.ACTIVE, 0)
    assert task.next_run_at > datetime.now(UTC)


async def test_a_finished_task_needs_a_new_time_to_go_on(client, headers, db_pool):
    task_id = await _created_id(client, headers)
    await db_pool.execute(
        """
        UPDATE scheduled_tasks SET status = 'paused', cron = NULL, run_at = $2,
            next_run_at = $2
        WHERE id = $1
        """,
        task_id,
        datetime.now(UTC) - timedelta(days=1),
    )
    response = await _patch(client, headers, task_id, {"status": "active"})
    assert response.status_code == 400
    response = await _patch(
        client, headers, task_id, {"status": "active", "schedule": WEEKDAYS}
    )
    assert response.status_code == 200


async def test_other_people_cannot_touch_a_task(client, headers, db_pool):
    task_id = await _created_id(client, headers)
    other = {"x-user-id": str(ULID())}
    assert (await _patch(client, other, task_id, {"name": "x"})).status_code == 404
    path = f"/scheduled-tasks/{task_id}"
    assert (await client.post(f"{path}/runs", headers=other)).status_code == 404
    assert (await client.delete(path, headers=other)).status_code == 404


async def test_run_now(client, headers):
    task_id = await _created_id(client, headers)
    path = f"/scheduled-tasks/{task_id}/runs"
    assert (await client.post(path, headers=headers)).status_code == 202
    assert (await client.post(path, headers=headers)).status_code == 409
    [run] = await ScheduledTaskRunsRepository().list_for_task(task_id, limit=5)
    assert run.status is RunStatus.QUEUED


async def test_delete(client, headers):
    task_id = await _created_id(client, headers)
    path = f"/scheduled-tasks/{task_id}"
    assert (await client.delete(path, headers=headers)).status_code == 204
    assert (await client.delete(path, headers=headers)).status_code == 404
