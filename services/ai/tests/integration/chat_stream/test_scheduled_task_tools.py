"""The tools Omni manages the user's scheduled tasks with."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from db import MessagesRepository, ToolApprovalsRepository
from db.tool_approvals import ToolApprovalStatus
from email_service.repository import can_send_email
from scheduled_tasks.models import EmailWhen, Recurring, ScheduledTask, TaskStatus
from scheduled_tasks.repository import (
    ScheduledTaskRunsRepository,
    ScheduledTasksRepository,
)
from scheduled_tasks.worker import ScheduledTaskWorker
from streaming.run import get_producer_task
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

LOAD = (
    "tool_call",
    {"name": "load_tool_set", "input": {"toolset": "scheduled_tasks"}, "id": "toolu_0"},
)
BRIEF = {
    "name": "Morning brief",
    "instructions": "Go through my calendar.",
    "cron": "0 8 * * 1-5",
    "timezone": "Europe/Berlin",
}


def call(name: str, tool_input: dict, call_id: str = "toolu_1"):
    return ("tool_call", {"name": name, "input": tool_input, "id": call_id})


@pytest.fixture
async def chat(seeded_chat, db_pool, redis_keys):
    yield seeded_chat
    _chat_id, user_id, _model_id = seeded_chat
    await db_pool.execute("DELETE FROM tasks WHERE task_type = 'scheduled_task_run'")
    await db_pool.execute("DELETE FROM scheduled_tasks WHERE user_id = $1", user_id)


async def add_task(user_id: str, **values) -> ScheduledTask:
    return await ScheduledTasksRepository().create(
        user_id,
        "Morning brief",
        "Go through my calendar.",
        Recurring(cron="0 8 * * *", timezone="Europe/Berlin"),
        now=datetime.now(UTC),
        **values,
    )


async def stream(app, chat_id: str) -> list:
    async with _client(app) as client:
        events = await collect_sse_events(client, chat_id)
    producer = get_producer_task(chat_id)
    if producer is not None:
        await producer
    return events


async def pending(chat_id: str):
    return await ToolApprovalsRepository().list_for_chat(
        chat_id=chat_id, statuses={ToolApprovalStatus.PENDING}
    )


def tool_results(llm: GatedRecordingLLM) -> list[str]:
    """What the tools answered, as the model saw it in its last call."""
    return [
        block["content"][0]["text"]
        for message in llm.calls[-1]["messages"]
        if message["role"] == "user" and isinstance(message["content"], list)
        for block in message["content"]
        if block["type"] == "tool_result"
    ]


async def test_a_task_is_created_once_the_user_approves(chat, redis_client):
    chat_id, user_id, model_id = chat
    llm = GatedRecordingLLM(
        [LOAD, call("create_scheduled_task", BRIEF), ("text", "Done.")], model_id
    )
    app = _build_chat_app(llm, redis_client, model_id)

    await stream(app, chat_id)

    assert "# Scheduled tasks" in llm.calls[0]["system_prompt"]
    [approval] = await pending(chat_id)
    assert approval.tool_input == BRIEF
    assert await ScheduledTasksRepository().list_for_user(user_id) == []

    await ToolApprovalsRepository().update_status(
        approval.id, ToolApprovalStatus.APPROVED, user_id
    )
    await stream(app, chat_id)

    [task] = await ScheduledTasksRepository().list_for_user(user_id)
    assert (task.name, task.instructions) == (BRIEF["name"], BRIEF["instructions"])
    assert task.schedule == Recurring(cron="0 8 * * 1-5", timezone="Europe/Berlin")
    assert json.loads(tool_results(llm)[-1])["status"] == "created"


@pytest.mark.parametrize(
    ("name", "tool_input", "problem"),
    [
        (
            "create_scheduled_task",
            {**BRIEF, "cron": "*/5 * * * *"},
            "once an hour at most",
        ),
        ("create_scheduled_task", {**BRIEF, "cron": "R * * * *"}, "isn't valid"),
        ("create_scheduled_task", {"name": "Brief"}, "instructions: Field required"),
        ("delete_scheduled_task", {"id": "nope"}, "doesn't exist"),
        ("update_scheduled_task", {"id": "nope", "name": "x"}, "doesn't exist"),
    ],
)
async def test_nobody_is_asked_to_approve_a_call_that_cant_work(
    chat, redis_client, name, tool_input, problem
):
    chat_id, _user_id, model_id = chat
    llm = GatedRecordingLLM(
        [LOAD, call(name, tool_input), ("text", "Sorry.")], model_id
    )

    await stream(_build_chat_app(llm, redis_client, model_id), chat_id)

    assert await pending(chat_id) == []
    assert problem in tool_results(llm)[-1]


async def test_listing_doesnt_ask_and_pausing_does(chat, redis_client):
    chat_id, user_id, model_id = chat
    task = await add_task(user_id)
    llm = GatedRecordingLLM(
        [
            LOAD,
            call("list_scheduled_tasks", {}),
            call("pause_scheduled_task", {"id": task.id}, "toolu_2"),
            ("text", "Paused."),
        ],
        model_id,
    )

    app = _build_chat_app(llm, redis_client, model_id)
    await stream(app, chat_id)

    [approval] = await pending(chat_id)
    assert approval.tool_name == "pause_scheduled_task"
    assert (await ScheduledTasksRepository().get(task.id)).status is TaskStatus.ACTIVE
    await ToolApprovalsRepository().update_status(
        approval.id, ToolApprovalStatus.APPROVED, user_id
    )
    await stream(app, chat_id)

    listed, paused = (json.loads(text) for text in tool_results(llm)[-2:])
    assert [entry["id"] for entry in listed["tasks"]] == [task.id]
    assert paused["status"] == "paused"
    assert (await ScheduledTasksRepository().get(task.id)).status is TaskStatus.PAUSED


async def test_a_new_time_keeps_the_tasks_time_zone(chat, redis_client, monkeypatch):
    chat_id, user_id, model_id = chat
    task = await add_task(user_id)
    monkeypatch.setenv("EMAIL_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("EMAIL_FROM", "omni@example.test")
    change = {"id": task.id, "cron": "30 7 * * *", "email_when": "every_run"}
    llm = GatedRecordingLLM(
        [LOAD, call("update_scheduled_task", change), ("text", "Moved.")], model_id
    )
    app = _build_chat_app(llm, redis_client, model_id)
    await stream(app, chat_id)
    [approval] = await pending(chat_id)
    await ToolApprovalsRepository().update_status(
        approval.id, ToolApprovalStatus.APPROVED, user_id
    )
    await stream(app, chat_id)

    changed = await ScheduledTasksRepository().get(task.id)
    assert changed.schedule == Recurring(cron="30 7 * * *", timezone="Europe/Berlin")
    assert changed.email_when is EmailWhen.EVERY_RUN
    assert changed.instructions == task.instructions


async def test_no_email_is_promised_without_a_provider(chat, redis_client, monkeypatch):
    chat_id, user_id, model_id = chat
    await add_task(user_id)
    monkeypatch.delenv("EMAIL_SMTP_HOST", raising=False)

    llm = GatedRecordingLLM(
        [
            LOAD,
            call("list_scheduled_tasks", {}),
            call(
                "create_scheduled_task", {**BRIEF, "email_when": "every_run"}, "toolu_2"
            ),
            ("text", "Sorry."),
        ],
        model_id,
    )

    await stream(_build_chat_app(llm, redis_client, model_id), chat_id)

    [tool] = [
        tool
        for tool in llm.calls[1]["tools"]
        if tool["name"] == "create_scheduled_task"
    ]
    assert "email_when" not in tool["input_schema"]["properties"]
    assert "No email provider is set up" in tool["description"]
    listed, created = tool_results(llm)[-2:]
    [entry] = json.loads(listed)["tasks"]
    assert "email_when" not in entry
    assert "No email provider is set up" in entry["email"]
    assert "No email provider is set up" in created
    assert await pending(chat_id) == []


async def test_a_connected_provider_offers_email(db_pool, monkeypatch):
    monkeypatch.delenv("EMAIL_SMTP_HOST", raising=False)
    assert await can_send_email(db_pool) is False
    provider_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO email_providers (id, name, provider_type, is_current)"
        " VALUES ($1, 'SMTP', 'smtp', TRUE)",
        provider_id,
    )
    try:
        assert await can_send_email(db_pool) is True
    finally:
        await db_pool.execute("DELETE FROM email_providers WHERE id = $1", provider_id)


async def test_a_scheduled_run_has_no_tools_for_tasks(chat, redis_client, db_pool):
    _chat_id, user_id, model_id = chat
    due = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    task = await ScheduledTasksRepository().create(
        user_id,
        "Morning brief",
        "Go through my calendar.",
        Recurring(cron="0 * * * *", timezone="UTC"),
        now=due - timedelta(seconds=1),
        model_id=model_id,
    )
    llm = GatedRecordingLLM(
        [LOAD, call("create_scheduled_task", BRIEF), ("text", "I can't.")], model_id
    )
    app = _build_chat_app(llm, redis_client, model_id)
    worker = ScheduledTaskWorker(app.state, redis_client)

    await worker.tick(datetime.now(UTC))
    await asyncio.gather(*worker.active)

    assert "# Scheduled tasks" not in llm.calls[0]["system_prompt"]
    assert "Unknown tool" in tool_results(llm)[-1]

    # Once the owner writes in the chat, it is a chat like any other.
    [scheduled] = await ScheduledTaskRunsRepository().list_for_task(task.id, 1)
    messages = MessagesRepository()
    path = await messages.get_active_path(scheduled.chat_id)
    await messages.create(
        scheduled.chat_id,
        {"role": "user", "content": "Do it at 9 instead."},
        parent_id=path[-1].id,
    )
    replied = GatedRecordingLLM([("text", "Sure.")], model_id)
    await stream(_build_chat_app(replied, redis_client, model_id), scheduled.chat_id)
    assert "# Scheduled tasks" in replied.calls[0]["system_prompt"]
    assert [t.id for t in await ScheduledTasksRepository().list_for_user(user_id)] == [
        task.id
    ]
    for _ in range(50):
        if await db_pool.fetchval(
            "SELECT count(*) FROM token_usage_events WHERE user_id = $1", user_id
        ):
            break
        await asyncio.sleep(0.1)
    await db_pool.execute("DELETE FROM token_usage_events WHERE user_id = $1", user_id)
    await db_pool.execute(
        "DELETE FROM chats WHERE user_id = $1 AND scheduled_run_id = $2",
        user_id,
        scheduled.id,
    )
