"""Tools for the user's scheduled tasks. The rules are those of the Scheduled page."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from anthropic.types import ToolParam
from pydantic import BaseModel, ConfigDict, ValidationError

from db.tool_approvals import ToolApprovalStatus
from scheduled_tasks.models import EmailWhen, Recurring, ScheduledTask, TaskStatus
from scheduled_tasks.service import (
    NewTask,
    ScheduledTaskError,
    ScheduledTaskService,
    ScheduleInput,
    TaskChanges,
)
from tools.registry import ToolContext, ToolResult

logger = logging.getLogger(__name__)

LIST_TASKS = "list_scheduled_tasks"
CREATE_TASK = "create_scheduled_task"
UPDATE_TASK = "update_scheduled_task"
PAUSE_TASK = "pause_scheduled_task"
RESUME_TASK = "resume_scheduled_task"
RUN_TASK = "run_scheduled_task"
DELETE_TASK = "delete_scheduled_task"

_LISTED_INSTRUCTIONS_CHARS = 300

_ID = {"type": "string", "description": "Id of the task, from list_scheduled_tasks."}
_INSTRUCTIONS = (
    "What you should do in each run, written to yourself. It has to make sense without "
    "this chat."
)
_SCHEDULE_PROPERTIES = {
    "cron": {
        "type": "string",
        "description": (
            "For a task that repeats: a cron expression with five fields, such as "
            "'0 8 * * 1-5' for weekdays at 8:00. Once an hour at most. 'L' as the day "
            "means the last day of the month."
        ),
    },
    "run_at": {
        "type": "string",
        "description": (
            "For a task that runs once: the local date and time, such as "
            "2026-03-14T09:30."
        ),
    },
    "timezone": {
        "type": "string",
        "description": (
            "IANA time zone of the schedule, such as Europe/Berlin. Leave it out unless "
            "the user means another one than their own."
        ),
    },
}
_EMAIL_WHEN = {
    "type": "string",
    "enum": [choice.value for choice in EmailWhen],
    "description": (
        "When to email the user: attention (the default) only if a run fails or waits "
        "for them, every_run also sends them each result, never sends nothing. Use "
        "every_run for a reminder, which is no use if the user doesn't see it."
    ),
}
_NO_EMAIL = (
    "No email provider is set up, so Omni can't email the user, not even if a run fails. "
    "Results only show on the Scheduled page. Don't promise an email. An admin can "
    "connect a provider in Settings > Email."
)


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _ListInput(_Input):
    id: str | None = None


class _TaskInput(_Input):
    id: str


class _ScheduleFields(_Input):
    cron: str | None = None
    run_at: datetime | None = None
    timezone: str | None = None
    email_when: EmailWhen | None = None


class _CreateInput(_ScheduleFields):
    name: str
    instructions: str


class _UpdateInput(_ScheduleFields):
    id: str
    name: str | None = None
    instructions: str | None = None


@dataclass(frozen=True)
class _Tool:
    definition: ToolParam
    run: Callable[[dict, str, ToolContext], Awaitable[ToolResult]]
    asks: bool


class ScheduledTaskToolHandler:
    def __init__(self, service: ScheduledTaskService, *, can_email: bool) -> None:
        self._service = service
        self._can_email = can_email
        email_when = {"email_when": _EMAIL_WHEN} if can_email else {}
        email_note = "" if can_email else f" {_NO_EMAIL}"
        tools = [
            _Tool(
                _definition(
                    LIST_TASKS,
                    "List the user's scheduled tasks with their ids, schedules and next "
                    "runs. Long instructions are cut; pass an id to read one task in full.",
                    {"id": {"type": "string", "description": "Only this task."}},
                ),
                self._list,
                asks=False,
            ),
            _Tool(
                _definition(
                    CREATE_TASK,
                    "Schedule a task for the user. Give either cron or run_at. The user "
                    "approves it first. In a project chat, the task belongs to the project."
                    + email_note,
                    {
                        "name": {
                            "type": "string",
                            "description": "Short name, such as 'Morning brief'.",
                        },
                        "instructions": {
                            "type": "string",
                            "description": _INSTRUCTIONS,
                        },
                        **_SCHEDULE_PROPERTIES,
                        **email_when,
                    },
                    required=["name", "instructions"],
                ),
                self._create,
                asks=True,
            ),
            _Tool(
                _definition(
                    UPDATE_TASK,
                    "Change a scheduled task. Pass only what changes. New instructions "
                    "replace the old ones, so read those in full first. The user "
                    "approves the change first." + email_note,
                    {
                        "id": _ID,
                        "name": {"type": "string", "description": "New name."},
                        "instructions": {
                            "type": "string",
                            "description": _INSTRUCTIONS,
                        },
                        **_SCHEDULE_PROPERTIES,
                        **email_when,
                    },
                    required=["id"],
                ),
                self._update,
                asks=True,
            ),
            _Tool(
                _definition(
                    PAUSE_TASK,
                    "Pause a scheduled task. It keeps everything but doesn't run. The "
                    "user approves it first.",
                    {"id": _ID},
                    required=["id"],
                ),
                self._pause,
                asks=True,
            ),
            _Tool(
                _definition(
                    RESUME_TASK,
                    "Turn a paused task back on. The user approves it first.",
                    {"id": _ID},
                    required=["id"],
                ),
                self._resume,
                asks=True,
            ),
            _Tool(
                _definition(
                    RUN_TASK,
                    "Start a run of a scheduled task now, in a chat of its own. The user "
                    "approves it first. You don't see the result here, and a run started "
                    "this way never sends an email. The user finds the result on the "
                    "Scheduled page.",
                    {"id": _ID},
                    required=["id"],
                ),
                self._run_now,
                asks=True,
            ),
            _Tool(
                _definition(
                    DELETE_TASK,
                    "Delete a scheduled task for good. The user approves it first.",
                    {"id": _ID},
                    required=["id"],
                ),
                self._delete,
                asks=True,
            ),
        ]
        self._tools = {tool.definition["name"]: tool for tool in tools}

    def get_tools(self) -> list[ToolParam]:
        return [tool.definition for tool in self._tools.values()]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in self._tools

    def requires_approval(self, tool_name: str) -> bool:
        return self._tools[tool_name].asks

    async def input_problem(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> str | None:
        if context.user_id is None:
            return None
        now = datetime.now(UTC)
        try:
            if tool_name == CREATE_TASK:
                await self._service.check_create(
                    context.user_id, self._new_task(tool_input, context), now
                )
            elif tool_name == UPDATE_TASK:
                task, changes = await self._changes(tool_input, context.user_id)
                await self._service.check_update(task, changes, now)
            else:
                task_id = _TaskInput.model_validate(tool_input).id
                await self._service.get(context.user_id, task_id)
        except ValidationError as error:
            return _invalid(error)
        except ScheduledTaskError as error:
            return str(error)
        return None

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if context.user_id is None:
            return _text("Scheduled tasks need a signed-in user.", is_error=True)
        tool = self._tools[tool_name]
        # What is scheduled keeps running after the chat ends, so the user has to have
        # seen it, however the chat handles other approvals.
        if tool.asks and (
            context.approval is None
            or context.approval.status != ToolApprovalStatus.APPROVED
        ):
            return _text("The user has to approve this first.", is_error=True)
        try:
            return await tool.run(tool_input, context.user_id, context)
        except ValidationError as error:
            return _text(_invalid(error), is_error=True)
        except ScheduledTaskError as error:
            return _text(str(error), is_error=True)
        except Exception:
            logger.exception("%s failed for user %s", tool_name, context.user_id)
            return _text(f"{tool_name} failed.", is_error=True)

    async def _list(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        params = _ListInput.model_validate(tool_input)
        if params.id is not None:
            return _json(
                {"task": self._describe(await self._service.get(user_id, params.id))}
            )
        tasks = await self._service.list(user_id)
        return _json({"tasks": [self._describe(task, shorten=True) for task in tasks]})

    async def _create(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        task = await self._service.create(user_id, self._new_task(tool_input, context))
        return self._done("created", task)

    async def _update(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        task, changes = await self._changes(tool_input, user_id)
        return self._done(
            "changed", await self._service.update(user_id, task.id, changes)
        )

    async def _pause(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        return await self._set_status(tool_input, user_id, TaskStatus.PAUSED)

    async def _resume(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        return await self._set_status(tool_input, user_id, TaskStatus.ACTIVE)

    async def _set_status(
        self, tool_input: dict, user_id: str, status: TaskStatus
    ) -> ToolResult:
        task_id = _TaskInput.model_validate(tool_input).id
        task = await self._service.update(user_id, task_id, TaskChanges(status=status))
        return self._done("paused" if status is TaskStatus.PAUSED else "resumed", task)

    async def _run_now(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        task_id = _TaskInput.model_validate(tool_input).id
        await self._service.run_now(user_id, task_id)
        return self._done("run started", await self._service.get(user_id, task_id))

    async def _delete(
        self, tool_input: dict, user_id: str, context: ToolContext
    ) -> ToolResult:
        task_id = _TaskInput.model_validate(tool_input).id
        task = await self._service.delete(user_id, task_id)
        return _json({"status": "deleted", "name": task.name})

    async def _changes(
        self, tool_input: dict, user_id: str
    ) -> tuple[ScheduledTask, TaskChanges]:
        params = _UpdateInput.model_validate(tool_input)
        self._check_email(params)
        task = await self._service.get(user_id, params.id)
        schedule: ScheduleInput | None = None
        if params.cron is not None or params.run_at is not None:
            schedule = ScheduleInput(
                cron=params.cron,
                local_time=params.run_at,
                timezone=params.timezone or task.schedule.timezone,
            )
        elif params.timezone is not None:
            raise ScheduledTaskError(
                "To change the time zone, give cron or run_at too."
            )
        changes = TaskChanges(
            name=params.name,
            instructions=params.instructions,
            schedule=schedule,
            email_when=params.email_when,
        )
        if changes == TaskChanges():
            raise ScheduledTaskError("Say what to change.")
        return task, changes

    def _new_task(self, tool_input: dict, context: ToolContext) -> NewTask:
        params = _CreateInput.model_validate(tool_input)
        self._check_email(params)
        return NewTask(
            name=params.name,
            instructions=params.instructions,
            schedule=ScheduleInput(
                cron=params.cron, local_time=params.run_at, timezone=params.timezone
            ),
            project_id=context.project_id,
            email_when=params.email_when or EmailWhen.ATTENTION,
        )

    def _check_email(self, params: _ScheduleFields) -> None:
        if not self._can_email and params.email_when not in (None, EmailWhen.NEVER):
            raise ScheduledTaskError(_NO_EMAIL)

    def _describe(
        self, task: ScheduledTask, *, shorten: bool = False
    ) -> dict[str, str | None]:
        email = (
            {"email_when": task.email_when.value}
            if self._can_email
            else {"email": _NO_EMAIL}
        )
        return {**_describe(task, shorten=shorten), **email}

    def _done(self, status: str, task: ScheduledTask) -> ToolResult:
        return _json({"status": status, "task": self._describe(task, shorten=True)})


def _definition(
    name: str,
    description: str,
    properties: dict[str, dict],
    required: list[str] | None = None,
) -> ToolParam:
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
        },
    }


def _describe(task: ScheduledTask, *, shorten: bool = False) -> dict[str, str | None]:
    zone = ZoneInfo(task.schedule.timezone)

    def local(moment: datetime) -> str:
        return moment.astimezone(zone).strftime("%Y-%m-%dT%H:%M")

    instructions = task.instructions
    if shorten and len(instructions) > _LISTED_INSTRUCTIONS_CHARS:
        instructions = f"{instructions[:_LISTED_INSTRUCTIONS_CHARS]}… (cut)"
    app_url = os.environ.get("APP_URL")
    described: dict[str, str | None] = {
        "id": task.id,
        "name": task.name,
        "status": task.status.value,
        "timezone": task.schedule.timezone,
        "next_run": local(task.next_run_at) if task.next_run_at else None,
        "instructions": instructions,
    }
    if isinstance(task.schedule, Recurring):
        described["cron"] = task.schedule.cron
    else:
        described["run_at"] = local(task.schedule.at)
    if app_url:
        described["link"] = f"{app_url.rstrip('/')}/scheduled/{task.id}"
    return described


def _invalid(error: ValidationError) -> str:
    problems = "; ".join(
        f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
        for problem in error.errors()
    )
    return f"Invalid parameters: {problems}"


def _json(payload: dict[str, object]) -> ToolResult:
    return _text(json.dumps(payload, ensure_ascii=False))


def _text(text: str, *, is_error: bool = False) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": text}], is_error=is_error)
