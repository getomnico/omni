"""What a person may do with their scheduled tasks.

The Scheduled page and the chat tools both go through here, so the same rules hold in
both. The messages of the errors are shown to the person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from redis.asyncio import Redis

from db import (
    ConfigurationRepository,
    ProjectsRepository,
    ToolApprovalsRepository,
    ToolApprovalStatus,
    UsersRepository,
)
from provider_cache import ProviderCache
from scheduled_tasks.models import (
    EmailWhen,
    Once,
    Recurring,
    RunStatus,
    Schedule,
    ScheduledTask,
    ScheduledTaskRun,
    TaskStatus,
)
from scheduled_tasks.repository import (
    MAX_ACTIVE_TASKS,
    ColumnValue,
    ScheduledTaskRunsRepository,
    ScheduledTasksRepository,
    schedule_columns,
)
from scheduled_tasks.schedule import next_run_after
from streaming.activity import clear_waiting, publish_scheduled_tasks_changed
from streaming.run import run_lock_key

MAX_NAME_LENGTH = 100
MAX_INSTRUCTIONS_LENGTH = 20_000


class ScheduledTaskError(Exception):
    """A request that can't be carried out, in words for the person who made it."""


class ScheduledTaskNotFoundError(ScheduledTaskError):
    pass


class ScheduledTaskConflictError(ScheduledTaskError):
    pass


@dataclass(frozen=True)
class ScheduleInput:
    """Either a cron expression or one moment, both read in the time zone."""

    cron: str | None = None
    local_time: datetime | None = None
    # None means the one in the owner's profile.
    timezone: str | None = None


@dataclass(frozen=True)
class NewTask:
    name: str
    instructions: str
    schedule: ScheduleInput
    model_id: str | None = None
    project_id: str | None = None
    email_when: EmailWhen = EmailWhen.ATTENTION


@dataclass(frozen=True)
class TaskChanges:
    """What to change. None leaves a field as it is."""

    name: str | None = None
    instructions: str | None = None
    schedule: ScheduleInput | None = None
    # The empty value of a model is Auto, so changing it needs a flag of its own.
    change_model: bool = False
    model_id: str | None = None
    email_when: EmailWhen | None = None
    status: TaskStatus | None = None


class ScheduledTaskService:
    def __init__(
        self, provider_cache: ProviderCache, redis_client: Redis | None
    ) -> None:
        self.provider_cache = provider_cache
        self.redis_client = redis_client
        self.tasks = ScheduledTasksRepository()

    async def list(self, user_id: str) -> list[ScheduledTask]:
        return await self.tasks.list_for_user(user_id)

    async def get(self, user_id: str, task_id: str) -> ScheduledTask:
        task = await self.tasks.get(task_id)
        if task is None or task.is_deleted or task.user_id != user_id:
            raise ScheduledTaskNotFoundError("This task doesn't exist any more.")
        return task

    async def check_create(self, user_id: str, new: NewTask, now: datetime) -> Schedule:
        """Raise if the task can't be created. Returns its schedule."""
        await self._require_enabled()
        _name(new.name)
        _instructions(new.instructions)
        schedule = await self._schedule(user_id, new.schedule, now)
        await self._check_model(new.model_id)
        if new.project_id is not None:
            project = await ProjectsRepository().get(new.project_id)
            if project is None or project.user_id != user_id:
                raise ScheduledTaskError("The project doesn't exist any more.")
        return schedule

    async def create(self, user_id: str, new: NewTask) -> ScheduledTask:
        now = datetime.now(UTC)
        schedule = await self.check_create(user_id, new, now)
        task = await self.tasks.create(
            user_id,
            _name(new.name),
            _instructions(new.instructions),
            schedule,
            now=now,
            project_id=new.project_id,
            model_id=new.model_id,
            email_when=new.email_when,
        )
        if task is None:
            raise _too_many_tasks()
        await self._changed(user_id)
        return task

    async def check_update(
        self, task: ScheduledTask, changes: TaskChanges, now: datetime
    ) -> dict[str, ColumnValue]:
        """Raise if the task can't be changed like this. Returns the new values."""
        columns: dict[str, ColumnValue] = {}
        if changes.name is not None:
            columns["name"] = _name(changes.name)
        if changes.instructions is not None:
            columns["instructions"] = _instructions(changes.instructions)
        if changes.change_model:
            await self._check_model(changes.model_id)
            columns["model_id"] = changes.model_id
        if changes.email_when is not None:
            columns["email_when"] = changes.email_when.value
        if changes.status is not None:
            columns["status"] = changes.status.value
        schedule = task.schedule
        if changes.schedule is not None:
            schedule = await self._schedule(task.user_id, changes.schedule, now)
            columns |= schedule_columns(schedule)

        resumed = (
            task.status is TaskStatus.PAUSED and changes.status is TaskStatus.ACTIVE
        )
        if resumed or changes.schedule is not None:
            next_run_at = next_run_after(schedule, now)
            if next_run_at is None:
                raise ScheduledTaskError(
                    "The time of this task has passed. Pick a new one first."
                )
            columns["next_run_at"] = next_run_at
        if resumed:
            columns["consecutive_failures"] = 0
        return columns

    async def update(
        self, user_id: str, task_id: str, changes: TaskChanges
    ) -> ScheduledTask:
        task = await self.get(user_id, task_id)
        columns = await self.check_update(task, changes, datetime.now(UTC))
        if not columns:
            return task

        updated = await self.tasks.update(task, columns)
        if updated is None:
            raise _too_many_tasks()
        await self._changed(user_id)
        return updated

    async def delete(self, user_id: str, task_id: str) -> ScheduledTask:
        task = await self.get(user_id, task_id)
        await self.tasks.delete(task.id)
        if self.redis_client is not None:
            await close_waiting_runs(self.redis_client, task)
        await self._changed(user_id)
        return task

    async def run_now(self, user_id: str, task_id: str) -> ScheduledTaskRun:
        await self._require_enabled()
        task = await self.get(user_id, task_id)
        run = await self.tasks.queue_now(task.id, datetime.now(UTC))
        if run is None:
            raise ScheduledTaskConflictError("This task is already running.")
        await self._changed(user_id)
        return run

    async def _changed(self, user_id: str) -> None:
        if self.redis_client is not None:
            await publish_scheduled_tasks_changed(self.redis_client, user_id)

    async def _require_enabled(self) -> None:
        configuration = await ConfigurationRepository().get_global_configuration()
        if not configuration.scheduled_tasks_enabled:
            raise ScheduledTaskConflictError("An admin has turned scheduled tasks off.")

    async def _check_model(self, model_id: str | None) -> None:
        if (
            model_id is not None
            and await self.provider_cache.resolve_for_model(model_id) is None
        ):
            raise ScheduledTaskError("This model isn't available any more.")

    async def _schedule(
        self, user_id: str, given: ScheduleInput, now: datetime
    ) -> Schedule:
        timezone = given.timezone
        if timezone is None:
            owner = await UsersRepository().find_by_id(user_id)
            timezone = (owner.timezone if owner is not None else None) or "UTC"
        return parse_schedule(replace(given, timezone=timezone), now)


async def close_waiting_runs(redis_client: Redis, task: ScheduledTask) -> None:
    """Withdraw what earlier runs asked, so one task never has a pile of requests."""
    runs = ScheduledTaskRunsRepository()
    approvals = ToolApprovalsRepository()
    for run in await runs.list_waiting(task.id):
        if run.chat_id is not None:
            # The owner has just answered it.
            if await redis_client.exists(run_lock_key(run.chat_id)):
                continue
            for approval in await approvals.list_for_chat(
                chat_id=run.chat_id, statuses={ToolApprovalStatus.PENDING}
            ):
                await approvals.update_status(approval.id, ToolApprovalStatus.EXPIRED)
            await clear_waiting(redis_client, task.user_id, run.chat_id)
        await runs.set_status(run.id, RunStatus.EXPIRED)


def parse_schedule(given: ScheduleInput, now: datetime) -> Schedule:
    if given.timezone is None:
        raise ScheduledTaskError("The schedule needs a time zone.")
    try:
        zone = ZoneInfo(given.timezone)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ScheduledTaskError(f"Unknown time zone: {given.timezone}") from e

    if (given.cron is None) == (given.local_time is None):
        raise ScheduledTaskError("Give either a cron expression or one time.")

    if given.local_time is not None:
        # A time that carries its own offset already says which moment it means.
        local = given.local_time
        if local.tzinfo is None:
            local = local.replace(tzinfo=zone)
        at = local.astimezone(UTC)
        if at <= now:
            raise ScheduledTaskError("This time has passed. Pick a later one.")
        return Once(at=at, timezone=given.timezone)

    cron = " ".join(given.cron.split())
    # More fields would add seconds or years, and names like @daily hide the minute.
    if len(cron.split(" ")) != 5:
        raise ScheduledTaskError("The cron expression needs five fields.")
    # croniter reads R as a random value, picked anew for every run.
    if re.search(r"\bR\b", cron, re.IGNORECASE):
        raise ScheduledTaskError("The cron expression isn't valid.")
    schedule = Recurring(cron=cron, timezone=given.timezone)
    try:
        minutes = croniter.expand(cron)[0][0]
        next_run_after(schedule, now)
    except ValueError as e:
        raise ScheduledTaskError("The cron expression isn't valid.") from e
    if len(minutes) != 1 or minutes[0] == "*":
        raise ScheduledTaskError("A task can run once an hour at most.")
    return schedule


def _name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise ScheduledTaskError("Give the task a name.")
    if len(name) > MAX_NAME_LENGTH:
        raise ScheduledTaskError(f"Keep the name under {MAX_NAME_LENGTH} characters.")
    return name


def _instructions(instructions: str) -> str:
    instructions = instructions.strip()
    if not instructions:
        raise ScheduledTaskError("Say what Omni should do.")
    if len(instructions) > MAX_INSTRUCTIONS_LENGTH:
        raise ScheduledTaskError(
            f"Keep the instructions under {MAX_INSTRUCTIONS_LENGTH} characters."
        )
    return instructions


def _too_many_tasks() -> ScheduledTaskConflictError:
    return ScheduledTaskConflictError(
        f"You already have {MAX_ACTIVE_TASKS} active tasks. Pause or delete one first."
    )
