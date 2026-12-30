"""Runs scheduled tasks: every run is a chat that Omni starts for the task's owner.

A worker holds a run only until its chat stops. If the chat stops to ask the owner
something, the run waits, and the chat goes on like any other once they answer.

A failed attempt is tried again in a new chat, unless it ran an action the owner always
allows. Trying that again could make the same change twice. Any other change needs the
owner's approval, which ends the attempt.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime

from fastapi import HTTPException
from redis.asyncio import Redis

from db import (
    ChatsRepository,
    ClaimOptions,
    ConfigurationRepository,
    MessagesRepository,
    Task,
    TaskQueueRepository,
    ToolApprovalsRepository,
    UsersRepository,
)
from db.messages import owner_replied
from extensions import UsageDeniedError
from routers.chat import prepare_run, route_if_needed, start_run
from scheduled_tasks.emails import email_owner
from scheduled_tasks.models import (
    RunStatus,
    RunTrigger,
    ScheduledTask,
    ScheduledTaskRun,
    TaskStatus,
)
from scheduled_tasks.repository import (
    MAX_ATTEMPTS,
    QUEUE_TASK_TYPE,
    STATUS_AFTER,
    ScheduledTaskRunsRepository,
    ScheduledTasksRepository,
)
from scheduled_tasks.service import close_waiting_runs
from state import AppState
from streaming.activity import RunOutcome, publish_scheduled_tasks_changed
from streaming.persist import StreamErrorEvent, stream_error_event
from streaming.run import RunResult, run_lock_key

logger = logging.getLogger(__name__)

_POLL_SECONDS = 5
_MAX_CONCURRENT_RUNS = 3
_LEASE_SECONDS = 300
_HEARTBEAT_SECONDS = 30
_RETRY_DELAYS_SECONDS = (30, 120)


async def run_scheduled_tasks(state: AppState) -> None:
    """Every worker process runs this. Each run is claimed by one of them."""
    if state.redis_client is None:
        logger.error("Scheduled tasks need Redis, so none will run")
        return
    worker = ScheduledTaskWorker(state, state.redis_client)
    while True:
        try:
            await worker.tick(datetime.now(UTC))
        except Exception:
            logger.exception("Scheduled tasks could not be checked")
        await asyncio.sleep(_POLL_SECONDS)


class ScheduledTaskWorker:
    def __init__(self, state: AppState, redis_client: Redis) -> None:
        self.state = state
        self.redis_client = redis_client
        self.tasks = ScheduledTasksRepository()
        self.runs = ScheduledTaskRunsRepository()
        self.queue = TaskQueueRepository()
        self.active: set[asyncio.Task[None]] = set()

    async def tick(self, now: datetime) -> None:
        await self.queue.recover_stale(QUEUE_TASK_TYPE, _LEASE_SECONDS)
        for run in await self.runs.fail_abandoned():
            await self._count_failure(run)
            await self._report(run.id)

        configuration = await ConfigurationRepository().get_global_configuration()
        if not configuration.scheduled_tasks_enabled:
            return
        for run in await self.tasks.queue_due(now):
            await self._announce(run.task_id)

        while len(self.active) < _MAX_CONCURRENT_RUNS:
            claim = await self.queue.claim(
                QUEUE_TASK_TYPE,
                "omni-ai",
                ClaimOptions(
                    max_concurrency=_MAX_CONCURRENT_RUNS, lease_seconds=_LEASE_SECONDS
                ),
            )
            if not claim.tasks:
                return
            job = asyncio.create_task(self._work(claim.tasks[0], claim.claim_token))
            self.active.add(job)
            job.add_done_callback(self.active.discard)

    async def _work(self, queued: Task, claim_token: str) -> None:
        attempt = asyncio.create_task(self._attempt(queued, claim_token))
        try:
            while not attempt.done():
                await asyncio.wait({attempt}, timeout=_HEARTBEAT_SECONDS)
                if not attempt.done() and not await self.queue.heartbeat(
                    queued.id, claim_token, _LEASE_SECONDS
                ):
                    logger.warning("Lost scheduled run %s to another worker", queued.id)
                    return
            await attempt
        except Exception:
            # The lease runs out, and the run is tried again or failed.
            logger.exception("Scheduled run %s broke off", queued.id)
        finally:
            attempt.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await attempt

    async def _attempt(self, queued: Task, claim_token: str) -> None:
        run = await self.runs.get(queued.id)
        # Finished by an attempt that died before it could tell the queue.
        if run is None or run.status not in (RunStatus.QUEUED, RunStatus.RUNNING):
            await self.queue.complete([queued.id], claim_token)
            return
        task = await self.tasks.get(run.task_id)
        if task is None:
            raise ValueError(f"Scheduled run {run.id} has no task")

        if not await self._may_run(task, run):
            await self.runs.set_status(run.id, RunStatus.SKIPPED)
            await self._announce(task.id)
            await self.queue.complete([queued.id], claim_token)
            return

        if await self._made_changes(run.id):
            await self.runs.set_status(
                run.id,
                RunStatus.FAILED,
                "Omni stopped before the run was finished. It wasn't tried again, "
                "because it may have made changes already.",
            )
            await self._count_failure(run)
            await self.queue.complete([queued.id], claim_token)
            await self._report(run.id)
            return

        try:
            result = await self._run_chat(task, run)
            retryable = result.error is not None and _is_retryable(result.error)
            usage_denied = result.error is not None and "usageDenied" in result.error
        except Exception as e:
            logger.exception("Scheduled run %s could not be started", run.id)
            usage_denied = isinstance(e, UsageDeniedError)
            retryable = not usage_denied
            result = RunResult(RunOutcome.FAILED, stream_error_event(_plain_error(e)))

        if result.outcome is not RunOutcome.FAILED:
            await self.runs.set_status(run.id, STATUS_AFTER[result.outcome])
            if result.outcome is not RunOutcome.STOPPED:
                await self.tasks.record_success(task.id)
            await self.queue.complete([queued.id], claim_token)
            await self._report(run.id)
            return

        error = result.error["message"] if result.error is not None else "Unknown error"
        logger.warning("Scheduled run %s failed: %s", run.id, error)
        will_retry = (
            retryable
            and queued.attempt_count < MAX_ATTEMPTS
            and not await self._made_changes(run.id)
        )
        await self.runs.set_status(
            run.id, RunStatus.QUEUED if will_retry else RunStatus.FAILED, error
        )
        if not will_retry and not usage_denied:
            await self._count_failure(run)
        await self.queue.fail(
            [queued.id],
            claim_token,
            error,
            retryable=will_retry,
            retry_delay_seconds=(
                _RETRY_DELAYS_SECONDS[queued.attempt_count - 1] if will_retry else 0
            ),
        )
        if will_retry:
            await self._announce(task.id)
        else:
            await self._report(run.id)

    async def _announce(self, task_id: str) -> None:
        task = await self.tasks.get(task_id)
        if task is not None:
            await publish_scheduled_tasks_changed(self.redis_client, task.user_id)

    async def _report(self, run_id: str) -> None:
        """Tell the owner how the run ended, once that is settled."""
        run = await self.runs.get(run_id)
        task = await self.tasks.get(run.task_id) if run is not None else None
        if run is None or task is None:
            return
        await publish_scheduled_tasks_changed(self.redis_client, task.user_id)
        try:
            await email_owner(task, run)
        except Exception:
            logger.exception("No email could be sent about scheduled run %s", run.id)

    async def _made_changes(self, run_id: str) -> bool:
        """Whether the run's latest attempt acted without asking."""
        run = await self.runs.get(run_id)
        return (
            run is not None
            and run.chat_id is not None
            and await ToolApprovalsRepository().ran_without_asking(run.chat_id)
        )

    async def _may_run(self, task: ScheduledTask, run: ScheduledTaskRun) -> bool:
        owner = await UsersRepository().find_by_id(task.user_id)
        if owner is None or not owner.is_active or task.is_deleted:
            return False
        return task.status is TaskStatus.ACTIVE or run.trigger is RunTrigger.MANUAL

    async def _count_failure(self, run: ScheduledTaskRun) -> None:
        # Someone trying a task out shouldn't get it paused.
        if run.trigger is RunTrigger.SCHEDULE:
            await self.tasks.record_failure(run.task_id)

    async def _run_chat(self, task: ScheduledTask, run: ScheduledTaskRun) -> RunResult:
        await close_waiting_runs(self.redis_client, task)

        chats = ChatsRepository()
        if run.chat_id is not None and not await self._owner_took_over(run.chat_id):
            await chats.delete(run.chat_id)
        chat = await chats.create(
            user_id=task.user_id,
            title=task.name,
            model_id=await self._usable_model(task),
            project_id=task.project_id,
            scheduled_run_id=run.id,
        )
        await MessagesRepository().create(
            chat.id, {"role": "user", "content": task.instructions}
        )
        await self.runs.start(run.id, chat.id)
        await self._announce(task.id)

        chat, routed = await route_if_needed(self.state, chat)
        if chat.model_id is None:
            raise ValueError(f"Chat {chat.id} has no model")
        model = await self.state.provider_cache.resolve_for_model(chat.model_id)
        if model is None:
            raise HTTPException(status_code=409, detail="The model is not available.")
        prepared = await prepare_run(self.state, chat, model, routed=routed)
        if prepared is None:
            raise RuntimeError(f"Chat {chat.id} has nothing to answer")
        producer = await start_run(self.redis_client, prepared)
        if producer is None:
            raise RuntimeError(f"Chat {chat.id} already has a run")
        try:
            # Not awaited directly: a Stop from the owner cancels the producer, and
            # must not look like this worker being cancelled.
            await asyncio.wait({producer})
        except asyncio.CancelledError:
            producer.cancel()
            raise
        if producer.cancelled():
            return RunResult(RunOutcome.STOPPED)
        return producer.result()

    async def _owner_took_over(self, chat_id: str) -> bool:
        """Whether the owner went on in the chat of a failed attempt."""
        if await self.redis_client.exists(run_lock_key(chat_id)):
            return True
        return owner_replied(await MessagesRepository().get_active_path(chat_id))

    async def _usable_model(self, task: ScheduledTask) -> str | None:
        if task.model_id is None:
            return None
        model = await self.state.provider_cache.resolve_for_model(task.model_id)
        return task.model_id if model is not None else None


def _plain_error(error: Exception) -> Exception:
    # str() of an HTTPException puts the status code before the message.
    return Exception(error.detail) if isinstance(error, HTTPException) else error


def _is_retryable(error: StreamErrorEvent) -> bool:
    # Trying again would reach the same usage, output or step limit.
    return "usageDenied" not in error and "kind" not in error
