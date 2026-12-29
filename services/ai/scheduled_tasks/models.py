from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from asyncpg import Record


class TaskStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"


class EmailWhen(str, Enum):
    # A run failed or waits for the owner.
    ATTENTION = "attention"
    EVERY_RUN = "every_run"
    NEVER = "never"


class RunTrigger(str, Enum):
    SCHEDULE = "schedule"
    MANUAL = "manual"


class RunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"
    SKIPPED = "skipped"
    MISSED = "missed"
    EXPIRED = "expired"


@dataclass(frozen=True)
class Recurring:
    cron: str
    timezone: str


@dataclass(frozen=True)
class Once:
    at: datetime
    timezone: str


Schedule = Recurring | Once


@dataclass(frozen=True)
class ScheduledTask:
    id: str
    user_id: str
    project_id: str | None
    name: str
    instructions: str
    schedule: Schedule
    # None means Auto.
    model_id: str | None
    status: TaskStatus
    email_when: EmailWhen
    next_run_at: datetime | None
    consecutive_failures: int
    is_deleted: bool

    @classmethod
    def from_row(cls, row: Record) -> ScheduledTask:
        schedule: Schedule = (
            Recurring(cron=row["cron"], timezone=row["timezone"])
            if row["cron"] is not None
            else Once(at=row["run_at"], timezone=row["timezone"])
        )
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            project_id=row["project_id"],
            name=row["name"],
            instructions=row["instructions"],
            schedule=schedule,
            model_id=row["model_id"],
            status=TaskStatus(row["status"]),
            email_when=EmailWhen(row["email_when"]),
            next_run_at=row["next_run_at"],
            consecutive_failures=row["consecutive_failures"],
            is_deleted=row["is_deleted"],
        )


@dataclass(frozen=True)
class ScheduledTaskRun:
    id: str
    task_id: str
    chat_id: str | None
    trigger: RunTrigger
    status: RunStatus
    scheduled_for: datetime
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_row(cls, row: Record) -> ScheduledTaskRun:
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            chat_id=row["chat_id"],
            trigger=RunTrigger(row["trigger"]),
            status=RunStatus(row["status"]),
            scheduled_for=row["scheduled_for"],
            error=row["error"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )
