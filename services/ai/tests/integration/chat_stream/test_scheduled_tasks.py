"""Scheduled tasks: each run is a chat the server starts on its own."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

from db import ChatsRepository, MessagesRepository, ToolApprovalsRepository
from db.tool_approvals import ToolApprovalStatus
from email_service.sender import EmailSender, SendResult
from extensions import Deny, UsageDeniedError
from scheduled_tasks.models import (
    EmailWhen,
    Once,
    Recurring,
    RunStatus,
    ScheduledTask,
    ScheduledTaskRun,
    TaskStatus,
)
from scheduled_tasks.repository import (
    ScheduledTaskRunsRepository,
    ScheduledTasksRepository,
)
from scheduled_tasks.service import ScheduledTaskService
from scheduled_tasks.worker import ScheduledTaskWorker
from streaming.run import get_producer_task
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import (
    ScriptedActionHandler,
    _build_chat_app,
    _client,
    _install_scripted_registry,
)
from tests.integration.chat_stream.test_stream_auto_approve import (
    SAFE,
    SourceActionHandler,
    always_allow,
    one_call,
)
from tools import ToolResult

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HOURLY = Recurring(cron="0 * * * *", timezone="UTC")
SEND_EMAIL = ("tool_call", {"name": "gmail__send_email", "input": {}, "id": "toolu_1"})


@dataclass(frozen=True)
class Owner:
    user_id: str
    model_id: str


@pytest.fixture
async def owner(seeded_chat, db_pool, redis_keys):
    _chat_id, user_id, model_id = seeded_chat
    yield Owner(user_id, model_id)
    await db_pool.execute("DELETE FROM tasks WHERE task_type = 'scheduled_task_run'")
    # Usage is saved in the background, so a row can still arrive.
    for _ in range(50):
        try:
            await db_pool.execute(
                "DELETE FROM token_usage_events WHERE user_id = $1", user_id
            )
            await db_pool.execute(
                "DELETE FROM chats WHERE user_id = $1 AND scheduled_run_id IS NOT NULL",
                user_id,
            )
            break
        except asyncpg.ForeignKeyViolationError:
            await asyncio.sleep(0.1)
    await db_pool.execute("DELETE FROM scheduled_tasks WHERE user_id = $1", user_id)


@pytest.fixture
def sent_emails(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def send(self, to, subject, html, text=None):
        sent.append((subject, text))
        return SendResult(success=True)

    monkeypatch.setattr(EmailSender, "send", send)
    return sent


async def add_task(
    owner: Owner,
    *,
    due: datetime,
    schedule=HOURLY,
    email_when: EmailWhen = EmailWhen.ATTENTION,
) -> ScheduledTask:
    return await ScheduledTasksRepository().create(
        owner.user_id,
        "Morning brief",
        "Summarise what's new.",
        schedule,
        now=due - timedelta(seconds=1),
        model_id=owner.model_id,
        email_when=email_when,
    )


def this_hour() -> datetime:
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


def make_worker(llm: GatedRecordingLLM, redis_client, owner: Owner):
    app = _build_chat_app(llm, redis_client, owner.model_id)
    return ScheduledTaskWorker(app.state, redis_client), app


async def run_due(worker: ScheduledTaskWorker, now: datetime | None = None) -> None:
    await worker.tick(now or datetime.now(UTC))
    await asyncio.gather(*worker.active)


async def runs_of(task: ScheduledTask) -> list[ScheduledTaskRun]:
    return await ScheduledTaskRunsRepository().list_for_task(task.id, limit=50)


async def make_retry_due(db_pool) -> None:
    await db_pool.execute(
        "UPDATE tasks SET available_at = NOW() WHERE task_type = 'scheduled_task_run'"
    )


async def test_a_due_task_runs_as_a_chat_of_its_owner(owner, redis_client):
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([("text", "Here is your brief.")], owner.model_id)
    worker, _ = make_worker(llm, redis_client, owner)

    await run_due(worker)

    [run] = await runs_of(task)
    assert run.status is RunStatus.COMPLETED
    assert run.scheduled_for == this_hour()
    chat = await ChatsRepository().get(run.chat_id)
    assert (chat.user_id, chat.title) == (owner.user_id, "Morning brief")
    assert chat.scheduled_run_id == run.id
    messages = await MessagesRepository().get_active_path(chat.id)
    assert [m.message["role"] for m in messages] == ["user", "assistant"]
    assert messages[0].message["content"] == "Summarise what's new."
    assert "## Scheduled run" in llm.calls[0]["system_prompt"]

    await run_due(worker)
    assert len(await runs_of(task)) == 1


async def test_a_task_that_runs_once_is_not_due_again(owner, redis_client):
    at = this_hour()
    task = await add_task(owner, due=at, schedule=Once(at=at, timezone="UTC"))
    worker, _ = make_worker(
        GatedRecordingLLM([("text", "Done.")], owner.model_id), redis_client, owner
    )
    await run_due(worker)
    assert (await ScheduledTasksRepository().get(task.id)).next_run_at is None


@pytest.mark.parametrize(
    ("cron", "expected"),
    [("30 * * * *", TaskStatus.ACTIVE), ("0 99 * * *", TaskStatus.PAUSED)],
)
async def test_a_task_made_from_an_agent_gets_its_first_run_in_the_future(
    owner, redis_client, db_pool, cron, expected
):
    task = await add_task(owner, due=this_hour())
    await db_pool.execute(
        "UPDATE scheduled_tasks SET cron = $2, next_run_at = NULL WHERE id = $1",
        task.id,
        cron,
    )
    worker, _ = make_worker(GatedRecordingLLM([], owner.model_id), redis_client, owner)
    now = this_hour()

    await run_due(worker, now)

    moved = await ScheduledTasksRepository().get(task.id)
    assert moved.status is expected
    assert moved.next_run_at == (
        now + timedelta(minutes=30) if expected is TaskStatus.ACTIVE else None
    )
    assert await runs_of(task) == []


async def test_nothing_runs_while_scheduling_is_off(owner, redis_client, db_pool):
    task = await add_task(owner, due=this_hour())
    worker, _ = make_worker(GatedRecordingLLM([], owner.model_id), redis_client, owner)
    await db_pool.execute(
        """
        INSERT INTO configuration (scope, key, value)
        VALUES ('global', 'scheduled_tasks_enabled', '{"enabled": false}')
        """
    )
    try:
        await run_due(worker)
    finally:
        await db_pool.execute(
            "DELETE FROM configuration WHERE key = 'scheduled_tasks_enabled'"
        )
    assert await runs_of(task) == []


async def test_a_deactivated_owner_gets_no_runs(owner, redis_client, db_pool):
    task = await add_task(owner, due=this_hour())
    await db_pool.execute(
        "UPDATE users SET is_active = FALSE WHERE id = $1", owner.user_id
    )
    worker, _ = make_worker(GatedRecordingLLM([], owner.model_id), redis_client, owner)
    await run_due(worker)
    assert await runs_of(task) == []


@pytest.mark.parametrize(
    ("hours_late", "status"), [(3, RunStatus.QUEUED), (30, RunStatus.MISSED)]
)
async def test_runs_missed_while_omni_was_down(owner, hours_late, status):
    at = this_hour()
    task = await add_task(owner, due=at, schedule=Once(at=at, timezone="UTC"))
    await ScheduledTasksRepository().queue_due(at + timedelta(hours=hours_late))
    assert [run.status for run in await runs_of(task)] == [status]


async def test_a_run_is_skipped_while_the_last_one_is_going(owner):
    task = await add_task(owner, due=this_hour())
    tasks = ScheduledTasksRepository()
    await tasks.queue_due(this_hour())
    await tasks.queue_due(this_hour() + timedelta(hours=1))
    assert [run.status for run in await runs_of(task)] == [
        RunStatus.SKIPPED,
        RunStatus.QUEUED,
    ]
    assert await tasks.queue_now(task.id, datetime.now(UTC)) is None


async def test_a_failed_attempt_is_tried_again_in_a_new_chat(
    owner, redis_client, db_pool
):
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([("text", "Done.")], owner.model_id, fail_on_call=0)
    worker, _ = make_worker(llm, redis_client, owner)

    await run_due(worker)
    [failed] = await runs_of(task)
    assert failed.status is RunStatus.QUEUED
    assert "simulated failure" in failed.error

    await make_retry_due(db_pool)
    await run_due(worker)
    [run] = await runs_of(task)
    assert (run.status, run.error) == (RunStatus.COMPLETED, None)
    assert run.chat_id != failed.chat_id
    assert await ChatsRepository().get(failed.chat_id) is None
    # The log of the failed try stays with the run.
    tries = await db_pool.fetch(
        "SELECT id FROM chats WHERE scheduled_run_id = $1 ORDER BY id", run.id
    )
    assert [row["id"] for row in tries] == [failed.chat_id, run.chat_id]
    assert await MessagesRepository().get_active_path(failed.chat_id)


async def test_a_retry_keeps_a_chat_the_owner_replied_in(owner, redis_client, db_pool):
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([("text", "Done.")], owner.model_id, fail_on_call=0)
    worker, _ = make_worker(llm, redis_client, owner)
    await run_due(worker)
    [failed] = await runs_of(task)
    messages = MessagesRepository()
    path = await messages.get_active_path(failed.chat_id)
    await messages.create(
        failed.chat_id,
        {"role": "user", "content": "What went wrong?"},
        parent_id=path[-1].id,
    )

    await make_retry_due(db_pool)
    await run_due(worker)

    [run] = await runs_of(task)
    assert run.status is RunStatus.COMPLETED
    assert run.chat_id != failed.chat_id
    assert await ChatsRepository().get(failed.chat_id) is not None


async def test_a_task_pauses_after_five_failed_runs(owner, redis_client, db_pool):
    task = await add_task(owner, due=this_hour())
    await db_pool.execute(
        "UPDATE scheduled_tasks SET consecutive_failures = 4 WHERE id = $1", task.id
    )
    # Every call fails, because there is no response to give.
    worker, _ = make_worker(GatedRecordingLLM([], owner.model_id), redis_client, owner)
    for _ in range(3):
        await run_due(worker)
        await make_retry_due(db_pool)

    [run] = await runs_of(task)
    assert run.status is RunStatus.FAILED
    assert (await ScheduledTasksRepository().get(task.id)).status is TaskStatus.PAUSED


async def test_a_usage_limit_is_not_retried_or_counted(owner, redis_client):
    task = await add_task(owner, due=this_hour())
    denied = UsageDeniedError(Deny(reason="Monthly limit reached", scope="user"))
    llm = GatedRecordingLLM([], owner.model_id, fail_on_call=0, fail_exc=denied)
    worker, _ = make_worker(llm, redis_client, owner)

    await run_due(worker)

    [run] = await runs_of(task)
    assert run.status is RunStatus.FAILED
    assert (await ScheduledTasksRepository().get(task.id)).consecutive_failures == 0


async def test_a_run_waits_for_approval_and_then_goes_on(
    owner, redis_client, monkeypatch
):
    handler = ScriptedActionHandler(
        requires_approval=True,
        results=[ToolResult(content=[{"type": "text", "text": "sent"}])],
    )
    _install_scripted_registry(monkeypatch, handler)
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([SEND_EMAIL, ("text", "Sent.")], owner.model_id)
    worker, app = make_worker(llm, redis_client, owner)

    await run_due(worker)
    [run] = await runs_of(task)
    assert run.status is RunStatus.WAITING
    assert handler.executions == []

    approvals = ToolApprovalsRepository()
    [approval] = await approvals.list_for_chat(
        chat_id=run.chat_id, statuses=set(ToolApprovalStatus)
    )
    await approvals.update_status(
        approval.id, ToolApprovalStatus.APPROVED, owner.user_id
    )
    async with _client(app) as client:
        await collect_sse_events(client, run.chat_id)
    producer = get_producer_task(run.chat_id)
    if producer is not None:
        await producer

    assert len(handler.executions) == 1
    [run] = await runs_of(task)
    assert run.status is RunStatus.COMPLETED


async def test_the_next_run_closes_an_unanswered_request(
    owner, redis_client, monkeypatch
):
    handler = ScriptedActionHandler(requires_approval=True, results=[])
    _install_scripted_registry(monkeypatch, handler)
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([SEND_EMAIL, ("text", "Nothing to do.")], owner.model_id)
    worker, _ = make_worker(llm, redis_client, owner)

    await run_due(worker)
    await run_due(worker, datetime.now(UTC) + timedelta(hours=1))

    newer, older = await runs_of(task)
    assert (newer.status, older.status) == (RunStatus.COMPLETED, RunStatus.EXPIRED)
    [approval] = await ToolApprovalsRepository().list_for_chat(
        chat_id=older.chat_id, statuses=set(ToolApprovalStatus)
    )
    assert approval.status is ToolApprovalStatus.EXPIRED


async def test_stopping_the_chat_stops_the_run(owner, redis_client):
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([("text", "Too late.")], owner.model_id)
    llm.hold(0)
    worker, app = make_worker(llm, redis_client, owner)

    await worker.tick(datetime.now(UTC))
    while not llm.calls:
        await asyncio.sleep(0.05)
    [run] = await runs_of(task)
    assert run.status is RunStatus.RUNNING
    async with _client(app) as client:
        await client.post(f"/chat/{run.chat_id}/cancel")
    await asyncio.gather(*worker.active)

    [run] = await runs_of(task)
    assert run.status is RunStatus.STOPPED


async def test_a_run_whose_worker_died_too_often_fails(owner, redis_client, db_pool):
    task = await add_task(owner, due=this_hour())
    await ScheduledTasksRepository().queue_due(datetime.now(UTC))
    await db_pool.execute(
        """
        UPDATE tasks SET status = 'running', attempt_count = max_attempts,
            claim_token = id, claimed_by = 'gone', lease_expires_at = NOW()
        WHERE task_type = 'scheduled_task_run'
        """
    )
    worker, _ = make_worker(GatedRecordingLLM([], owner.model_id), redis_client, owner)
    await run_due(worker)

    [run] = await runs_of(task)
    assert run.status is RunStatus.FAILED
    assert (await ScheduledTasksRepository().get(task.id)).consecutive_failures == 1


async def test_a_run_that_acted_without_asking_is_not_tried_again(
    owner, redis_client, db_pool, monkeypatch
):
    await always_allow(db_pool, owner.user_id)
    handler = SourceActionHandler()
    _install_scripted_registry(monkeypatch, handler)
    task = await add_task(owner, due=this_hour())
    replies = [{"same_kind": True}, SAFE, {"same_kind": True}, SAFE]
    llm = one_call(owner.model_id, replies, fail_on_call=1)
    worker, _ = make_worker(llm, redis_client, owner)

    await run_due(worker)
    await make_retry_due(db_pool)
    await run_due(worker)

    assert len(handler.executions) == 1
    [run] = await runs_of(task)
    assert run.status is RunStatus.FAILED


async def test_a_run_that_acted_before_its_worker_died_is_not_tried_again(
    owner, redis_client, db_pool, monkeypatch, sent_emails
):
    await always_allow(db_pool, owner.user_id)
    handler = SourceActionHandler()
    _install_scripted_registry(monkeypatch, handler)
    task = await add_task(owner, due=this_hour())
    worker, _ = make_worker(
        one_call(owner.model_id, [{"same_kind": True}, SAFE]), redis_client, owner
    )
    await run_due(worker)
    # As a worker that died after the action would have left it.
    await db_pool.execute(
        "UPDATE scheduled_task_runs SET status = 'running' WHERE task_id = $1", task.id
    )
    await db_pool.execute(
        """
        UPDATE tasks SET status = 'pending', available_at = NOW(),
            completed_at = NULL, claim_token = NULL
        WHERE task_type = 'scheduled_task_run'
        """
    )

    await run_due(worker)

    assert len(handler.executions) == 1
    [run] = await runs_of(task)
    assert run.status is RunStatus.FAILED
    assert "may have made changes" in run.error
    assert [subject for subject, _ in sent_emails] == ["Morning brief failed"]


@pytest.mark.parametrize(
    ("email_when", "expected"),
    [
        (EmailWhen.ATTENTION, []),
        (EmailWhen.NEVER, []),
        (EmailWhen.EVERY_RUN, [("Morning brief", "Two meetings.")]),
    ],
)
async def test_emails_about_a_run_that_worked(
    owner, redis_client, sent_emails, monkeypatch, email_when, expected
):
    monkeypatch.delenv("APP_URL", raising=False)
    await add_task(owner, due=this_hour(), email_when=email_when)
    llm = GatedRecordingLLM([("text", "Two meetings.")], owner.model_id)
    worker, _ = make_worker(llm, redis_client, owner)
    await run_due(worker)
    assert sent_emails == expected


async def test_an_email_is_sent_only_after_the_last_attempt(
    owner, redis_client, db_pool, sent_emails
):
    await add_task(owner, due=this_hour())
    worker, _ = make_worker(GatedRecordingLLM([], owner.model_id), redis_client, owner)
    for sent_so_far in (0, 0, 1):
        await run_due(worker)
        assert len(sent_emails) == sent_so_far
        await make_retry_due(db_pool)
    assert sent_emails[0][0] == "Morning brief failed"


async def test_a_run_that_waits_emails_and_deleting_the_task_closes_it(
    owner, redis_client, sent_emails, monkeypatch
):
    handler = ScriptedActionHandler(requires_approval=True, results=[])
    _install_scripted_registry(monkeypatch, handler)
    task = await add_task(owner, due=this_hour())
    worker, app = make_worker(
        GatedRecordingLLM([SEND_EMAIL], owner.model_id), redis_client, owner
    )
    await run_due(worker)
    assert [subject for subject, _ in sent_emails] == ["Morning brief needs you"]

    service = ScheduledTaskService(app.state.provider_cache, redis_client)
    await service.delete(owner.user_id, task.id)
    [run] = await runs_of(task)
    assert run.status is RunStatus.EXPIRED


async def test_a_run_reads_settings_only_once_its_owner_joins(owner, redis_client):
    task = await add_task(owner, due=this_hour())
    llm = GatedRecordingLLM([("text", "Done."), ("text", "Sure.")], owner.model_id)
    worker, app = make_worker(llm, redis_client, owner)
    await run_due(worker)
    [run] = await runs_of(task)

    messages = MessagesRepository()
    path = await messages.get_active_path(run.chat_id)
    await messages.create(
        run.chat_id,
        {"role": "user", "content": "Why isn't Notion syncing?"},
        parent_id=path[-1].id,
    )
    async with _client(app) as client:
        await collect_sse_events(client, run.chat_id)

    alone, joined = llm.calls
    assert 'toolset="settings"' not in str(alone["system_prompt"])
    assert 'toolset="settings"' in str(joined["system_prompt"])
