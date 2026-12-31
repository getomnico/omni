"""Changes to scheduled tasks, for the web app, which reads them from the database.

The owner is taken from the `x-user-id` header the web app attaches.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from scheduled_tasks.models import EmailWhen, TaskStatus
from scheduled_tasks.service import (
    NewTask,
    ScheduledTaskConflictError,
    ScheduledTaskError,
    ScheduledTaskNotFoundError,
    ScheduledTaskService,
    ScheduleInput,
    TaskChanges,
)
from state import AppState

router = APIRouter(prefix="/scheduled-tasks", tags=["scheduled-tasks"])


class ScheduleBody(BaseModel):
    cron: str | None = None
    local_time: datetime | None = None
    timezone: str

    def to_input(self) -> ScheduleInput:
        return ScheduleInput(self.cron, self.local_time, self.timezone)


class CreateTaskBody(BaseModel):
    name: str
    instructions: str
    schedule: ScheduleBody


class UpdateTaskBody(BaseModel):
    name: str | None = None
    instructions: str | None = None
    schedule: ScheduleBody | None = None
    model_id: str | None = None
    email_when: EmailWhen | None = None
    status: TaskStatus | None = None


class TaskIdResponse(BaseModel):
    id: str


def _user_id(request: Request) -> str:
    user_id = request.headers.get("x-user-id")
    if not user_id:
        raise HTTPException(status_code=401, detail="User ID required")
    return user_id


def _service(request: Request) -> ScheduledTaskService:
    state: AppState = request.app.state
    return ScheduledTaskService(state.provider_cache, state.redis_client)


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except ScheduledTaskNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ScheduledTaskConflictError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ScheduledTaskError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("", status_code=201)
async def create_task(request: Request, body: CreateTaskBody) -> TaskIdResponse:
    with _refusals():
        task = await _service(request).create(
            _user_id(request),
            NewTask(
                name=body.name,
                instructions=body.instructions,
                schedule=body.schedule.to_input(),
            ),
        )
    return TaskIdResponse(id=task.id)


@router.patch("/{task_id}")
async def update_task(
    request: Request, task_id: str, body: UpdateTaskBody
) -> TaskIdResponse:
    with _refusals():
        task = await _service(request).update(
            _user_id(request),
            task_id,
            TaskChanges(
                name=body.name,
                instructions=body.instructions,
                schedule=body.schedule.to_input() if body.schedule else None,
                change_model="model_id" in body.model_fields_set,
                model_id=body.model_id,
                email_when=body.email_when,
                status=body.status,
            ),
        )
    return TaskIdResponse(id=task.id)


@router.delete("/{task_id}", status_code=204)
async def delete_task(request: Request, task_id: str) -> Response:
    with _refusals():
        await _service(request).delete(_user_id(request), task_id)
    return Response(status_code=204)


@router.post("/{task_id}/runs", status_code=202)
async def run_task_now(request: Request, task_id: str) -> TaskIdResponse:
    with _refusals():
        run = await _service(request).run_now(_user_id(request), task_id)
    return TaskIdResponse(id=run.id)
