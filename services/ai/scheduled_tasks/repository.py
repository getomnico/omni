"""Storage for `scheduled_tasks` and `scheduled_task_runs`.

A run waits its turn in the generic `tasks` queue, in a row with the same id.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from asyncpg import Connection, Pool
from ulid import ULID

from db.connection import get_db_pool
from db.task_queue import EnqueueTaskRequest, TaskQueueRepository
from scheduled_tasks.models import (
    EmailWhen,
    Once,
    Recurring,
    RunStatus,
    RunTrigger,
    Schedule,
    ScheduledTask,
    ScheduledTaskRun,
    TaskStatus,
)
from scheduled_tasks.schedule import latest_run_until, next_run_after
from streaming.activity import RunOutcome

logger = logging.getLogger(__name__)

QUEUE_TASK_TYPE = "scheduled_task_run"
MAX_ATTEMPTS = 3
PAUSE_AFTER_FAILURES = 5
MAX_ACTIVE_TASKS = 20
# How late a run may start after Omni was down.
CATCH_UP_WINDOW = timedelta(hours=12)
_REPLACEMENT_CRON = "0 9 * * *"

_TASK_COLUMNS = """
    t.id, t.user_id, t.project_id, t.name, t.instructions, t.cron, t.run_at, t.timezone,
    t.model_id, t.status, t.email_when, t.next_run_at, t.consecutive_failures, t.is_deleted
"""
_RUN_COLUMNS = """
    id, task_id, chat_id, trigger, status, scheduled_for, error, started_at, finished_at
"""

ColumnValue = str | int | datetime | None

STATUS_AFTER = {
    RunOutcome.COMPLETED: RunStatus.COMPLETED,
    RunOutcome.NEEDS_INPUT: RunStatus.WAITING,
    RunOutcome.FAILED: RunStatus.FAILED,
    RunOutcome.STOPPED: RunStatus.STOPPED,
}


class ScheduledTasksRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        return self.pool or await get_db_pool()

    async def create(
        self,
        user_id: str,
        name: str,
        instructions: str,
        schedule: Schedule,
        now: datetime,
        project_id: str | None = None,
        model_id: str | None = None,
        email_when: EmailWhen = EmailWhen.ATTENTION,
    ) -> ScheduledTask | None:
        """None if the owner already has as many active tasks as they may."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            if await _has_all_active_tasks(conn, user_id, besides=None):
                return None
            columns = schedule_columns(schedule)
            row = await conn.fetchrow(
                f"""
                INSERT INTO scheduled_tasks AS t (
                    id, user_id, project_id, name, instructions, cron, run_at, timezone,
                    model_id, email_when, next_run_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                RETURNING {_TASK_COLUMNS}
                """,
                str(ULID()),
                user_id,
                project_id,
                name,
                instructions,
                columns["cron"],
                columns["run_at"],
                columns["timezone"],
                model_id,
                email_when.value,
                next_run_after(schedule, now),
            )
        return ScheduledTask.from_row(row)

    async def update(
        self, task: ScheduledTask, columns: dict[str, ColumnValue]
    ) -> ScheduledTask | None:
        """Set only these columns, because the worker may be changing the others.

        None if the task would be one active task too many for its owner.
        """
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            starts = columns.get("status") == TaskStatus.ACTIVE.value or (
                "next_run_at" in columns and task.status is TaskStatus.ACTIVE
            )
            if starts and await _has_all_active_tasks(
                conn, task.user_id, besides=task.id
            ):
                return None
            assignments = ", ".join(
                f"{column} = ${number}" for number, column in enumerate(columns, 2)
            )
            row = await conn.fetchrow(
                f"""
                UPDATE scheduled_tasks AS t SET {assignments}
                WHERE t.id = $1 RETURNING {_TASK_COLUMNS}
                """,
                task.id,
                *columns.values(),
            )
        return ScheduledTask.from_row(row)

    async def delete(self, task_id: str) -> None:
        pool = await self._get_pool()
        await pool.execute(
            "UPDATE scheduled_tasks SET is_deleted = TRUE WHERE id = $1", task_id
        )

    async def list_for_user(self, user_id: str) -> list[ScheduledTask]:
        """The next to run first, and those with no next run last."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_TASK_COLUMNS} FROM scheduled_tasks t
            WHERE t.user_id = $1 AND NOT t.is_deleted
            ORDER BY t.next_run_at NULLS LAST, t.id
            """,
            user_id,
        )
        return [ScheduledTask.from_row(row) for row in rows]

    async def get(self, task_id: str) -> ScheduledTask | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            f"SELECT {_TASK_COLUMNS} FROM scheduled_tasks t WHERE t.id = $1", task_id
        )
        return ScheduledTask.from_row(row) if row is not None else None

    async def queue_due(self, now: datetime) -> list[ScheduledTaskRun]:
        """Record a run for every task that is due and set when each runs next."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await self._set_missing_next_runs(conn, now)
            rows = await conn.fetch(
                f"""
                SELECT {_TASK_COLUMNS}
                FROM scheduled_tasks t
                JOIN users u ON u.id = t.user_id
                WHERE t.status = 'active' AND NOT t.is_deleted
                  AND t.next_run_at <= $1 AND u.is_active
                ORDER BY t.next_run_at
                FOR UPDATE OF t SKIP LOCKED
                """,
                now,
            )
            return [
                await self._queue_one(conn, ScheduledTask.from_row(row), now)
                for row in rows
            ]

    async def _set_missing_next_runs(self, conn: Connection, now: datetime) -> None:
        """Tasks that a migration made from agents have no next run, as SQL can't read
        a cron expression."""
        rows = await conn.fetch(
            f"""
            SELECT {_TASK_COLUMNS} FROM scheduled_tasks t
            WHERE t.status = 'active' AND NOT t.is_deleted
              AND t.cron IS NOT NULL AND t.next_run_at IS NULL
            FOR UPDATE SKIP LOCKED
            """
        )
        for row in rows:
            task = ScheduledTask.from_row(row)
            try:
                next_run_at = next_run_after(task.schedule, now)
            except ValueError:
                # Agents took any text as a schedule. The owner has to pick a new one.
                logger.warning("Paused scheduled task %s: bad schedule", task.id)
                await conn.execute(
                    """
                    UPDATE scheduled_tasks SET status = 'paused', cron = $2 WHERE id = $1
                    """,
                    task.id,
                    _REPLACEMENT_CRON,
                )
                continue
            await conn.execute(
                "UPDATE scheduled_tasks SET next_run_at = $2 WHERE id = $1",
                task.id,
                next_run_at,
            )

    async def _queue_one(
        self, conn: Connection, task: ScheduledTask, now: datetime
    ) -> ScheduledTaskRun:
        if task.next_run_at is None:
            raise ValueError(f"Scheduled task {task.id} is not due")
        await conn.execute(
            "UPDATE scheduled_tasks SET next_run_at = $2 WHERE id = $1",
            task.id,
            next_run_after(task.schedule, now),
        )
        due = latest_run_until(task.schedule, task.next_run_at, now)
        if now - due > CATCH_UP_WINDOW:
            status = RunStatus.MISSED
        elif await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM scheduled_task_runs
                WHERE task_id = $1 AND status IN ('queued', 'running')
            )
            """,
            task.id,
        ):
            status = RunStatus.SKIPPED
        else:
            status = RunStatus.QUEUED
        return await _add_run(conn, task.id, RunTrigger.SCHEDULE, status, due)

    async def queue_now(self, task_id: str, now: datetime) -> ScheduledTaskRun | None:
        """Queue a run the owner asked for. None if the task already has one going."""
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            # Held against queue_due, which would otherwise add a run in between.
            await conn.execute(
                "SELECT 1 FROM scheduled_tasks WHERE id = $1 FOR UPDATE", task_id
            )
            if await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM scheduled_task_runs
                    WHERE task_id = $1 AND status IN ('queued', 'running')
                )
                """,
                task_id,
            ):
                return None
            return await _add_run(
                conn, task_id, RunTrigger.MANUAL, RunStatus.QUEUED, now
            )

    async def record_success(self, task_id: str) -> None:
        pool = await self._get_pool()
        await pool.execute(
            "UPDATE scheduled_tasks SET consecutive_failures = 0 WHERE id = $1", task_id
        )

    async def record_failure(self, task_id: str) -> None:
        """Count a failed run, and pause the task when too many failed in a row."""
        pool = await self._get_pool()
        await pool.execute(
            """
            UPDATE scheduled_tasks
            SET consecutive_failures = consecutive_failures + 1,
                status = CASE
                    WHEN consecutive_failures + 1 >= $2 THEN 'paused' ELSE status
                END
            WHERE id = $1
            """,
            task_id,
            PAUSE_AFTER_FAILURES,
        )


def schedule_columns(schedule: Schedule) -> dict[str, ColumnValue]:
    return {
        "cron": schedule.cron if isinstance(schedule, Recurring) else None,
        "run_at": schedule.at if isinstance(schedule, Once) else None,
        "timezone": schedule.timezone,
    }


async def _has_all_active_tasks(
    conn: Connection, user_id: str, besides: str | None
) -> bool:
    # Held until the end of the transaction, so two requests can't both take the last one.
    await conn.execute("SELECT 1 FROM users WHERE id = $1 FOR NO KEY UPDATE", user_id)
    active = await conn.fetchval(
        """
        SELECT count(*) FROM scheduled_tasks
        WHERE user_id = $1 AND id IS DISTINCT FROM $2
          AND status = 'active' AND NOT is_deleted AND next_run_at IS NOT NULL
        """,
        user_id,
        besides,
    )
    return active >= MAX_ACTIVE_TASKS


async def _add_run(
    conn: Connection,
    task_id: str,
    trigger: RunTrigger,
    status: RunStatus,
    scheduled_for: datetime,
) -> ScheduledTaskRun:
    row = await conn.fetchrow(
        f"""
        INSERT INTO scheduled_task_runs
            (id, task_id, trigger, status, scheduled_for, finished_at)
        VALUES (
            $1, $2, $3, $4, $5,
            CASE WHEN $4 = 'queued' THEN NULL ELSE NOW() END
        )
        RETURNING {_RUN_COLUMNS}
        """,
        str(ULID()),
        task_id,
        trigger.value,
        status.value,
        scheduled_for,
    )
    run = ScheduledTaskRun.from_row(row)
    if status is RunStatus.QUEUED:
        await TaskQueueRepository().enqueue_bulk(
            [
                EnqueueTaskRequest(
                    id=run.id,
                    task_type=QUEUE_TASK_TYPE,
                    payload={"run_id": run.id},
                    max_attempts=MAX_ATTEMPTS,
                )
            ],
            connection=conn,
        )
    return run


class ScheduledTaskRunsRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        return self.pool or await get_db_pool()

    async def get(self, run_id: str) -> ScheduledTaskRun | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            f"SELECT {_RUN_COLUMNS} FROM scheduled_task_runs WHERE id = $1", run_id
        )
        return ScheduledTaskRun.from_row(row) if row is not None else None

    async def list_for_task(self, task_id: str, limit: int) -> list[ScheduledTaskRun]:
        """The task's runs, newest first."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_RUN_COLUMNS} FROM scheduled_task_runs
            WHERE task_id = $1 ORDER BY scheduled_for DESC, id DESC LIMIT $2
            """,
            task_id,
            limit,
        )
        return [ScheduledTaskRun.from_row(row) for row in rows]

    async def start(self, run_id: str, chat_id: str) -> None:
        pool = await self._get_pool()
        await pool.execute(
            """
            UPDATE scheduled_task_runs
            SET status = 'running', chat_id = $2, error = NULL,
                started_at = COALESCE(started_at, NOW())
            WHERE id = $1
            """,
            run_id,
            chat_id,
        )

    async def set_status(
        self, run_id: str, status: RunStatus, error: str | None = None
    ) -> None:
        pool = await self._get_pool()
        await pool.execute(
            """
            UPDATE scheduled_task_runs
            SET status = $2, error = $3,
                finished_at = CASE
                    WHEN $2 IN ('queued', 'waiting') THEN NULL ELSE NOW()
                END
            WHERE id = $1
            """,
            run_id,
            status.value,
            error,
        )

    async def settle_waiting(
        self, chat_id: str, outcome: RunOutcome, error: str | None
    ) -> None:
        """Update the run that waited for its owner, after they let the chat go on."""
        pool = await self._get_pool()
        status = STATUS_AFTER[outcome]
        if status is RunStatus.WAITING:
            return
        await pool.execute(
            """
            UPDATE scheduled_task_runs
            SET status = $2, error = $3, finished_at = NOW()
            WHERE chat_id = $1 AND status = 'waiting'
            """,
            chat_id,
            status.value,
            error,
        )

    async def list_waiting(self, task_id: str) -> list[ScheduledTaskRun]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            SELECT {_RUN_COLUMNS} FROM scheduled_task_runs
            WHERE task_id = $1 AND status = 'waiting'
            """,
            task_id,
        )
        return [ScheduledTaskRun.from_row(row) for row in rows]

    async def fail_abandoned(self) -> list[ScheduledTaskRun]:
        """Fail runs whose worker died on their last attempt."""
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"""
            UPDATE scheduled_task_runs
            SET status = 'failed', finished_at = NOW(),
                error = 'Omni stopped before the run was finished.'
            WHERE status IN ('queued', 'running')
              AND id IN (
                  SELECT q.id FROM tasks q
                  WHERE q.task_type = $1 AND q.status = 'dead_letter'
              )
            RETURNING {_RUN_COLUMNS}
            """,
            QUEUE_TASK_TYPE,
        )
        return [ScheduledTaskRun.from_row(row) for row in rows]
