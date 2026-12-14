"""Local file tools: requests relayed to a fake desktop device over Redis."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from ulid import ULID

import routers.chat as chat_module
from db import ChatsRepository
from db.local_command_runs import CommandDecisionKind, LocalCommandRunsRepository
from db.tool_approvals import (
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client
from tools.local_tool_handler import (
    device_channel_key,
    device_roots_key,
    request_result_key,
)

pytestmark = pytest.mark.integration

ROOT_ID = "root-1"
ROOT_LABEL = "notes"

Responder = Callable[[dict], dict | None]


@dataclass
class FakeDevice:
    """Plays omni-web and the desktop app: answers requests published for the device."""

    redis_client: object
    device_id: str
    respond: Responder
    # What the device answers when a request is stopped, like the app reporting a killed command.
    on_cancel: dict | None = None
    requests: list[dict] = field(default_factory=list)
    cancels: list[str] = field(default_factory=list)

    async def run(self, subscribed: asyncio.Event) -> None:
        pubsub = self.redis_client.pubsub()
        await pubsub.subscribe(device_channel_key(self.device_id))
        subscribed.set()
        try:
            async for message in pubsub.listen():
                if message["type"] != "message":
                    continue
                payload = json.loads(message["data"])
                if payload["type"] == "tool_cancel":
                    self.cancels.append(payload["request_id"])
                    if self.on_cancel is not None:
                        await self.redis_client.rpush(
                            request_result_key(payload["request_id"]),
                            json.dumps({"id": payload["request_id"], **self.on_cancel}),
                        )
                    continue
                if payload["type"] != "tool_request":
                    continue
                request = payload["request"]
                self.requests.append(request)
                result = self.respond(request)
                if result is not None:
                    await self.redis_client.rpush(
                        request_result_key(request["id"]),
                        json.dumps({"id": request["id"], "command": None, **result}),
                    )
        finally:
            await pubsub.unsubscribe()
            await pubsub.aclose()


@contextlib.asynccontextmanager
async def online_device(
    redis_client, device_id: str, respond: Responder, on_cancel: dict | None = None
) -> AsyncIterator[FakeDevice]:
    device = FakeDevice(redis_client, device_id, respond, on_cancel)
    subscribed = asyncio.Event()
    task = asyncio.create_task(device.run(subscribed))
    await subscribed.wait()
    try:
        yield device
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def read_ok(request: dict) -> dict:
    return {"ok": True, "content": "1\thello from disk", "error": None}


@pytest.fixture
async def device_id(seeded_chat, db_pool) -> AsyncIterator[str]:
    _chat_id, user_id, _model_id = seeded_chat
    device_id = str(ULID())
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO devices (id, user_id, name, platform, token_hash) VALUES ($1, $2, $3, $4, $5)",
            device_id,
            user_id,
            "Test laptop",
            "linux",
            hashlib.sha256(device_id.encode()).hexdigest(),
        )
    try:
        yield device_id
    finally:
        async with db_pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM chat_local_folders WHERE device_id = $1", device_id
            )
            await conn.execute(
                "DELETE FROM tool_approvals WHERE chat_id = $1", _chat_id
            )
            await conn.execute(
                "DELETE FROM local_command_runs WHERE chat_id = $1", _chat_id
            )
            await conn.execute("DELETE FROM devices WHERE id = $1", device_id)


async def attach_folder(
    db_pool, chat_id: str, device_id: str, edits_approval_id: str | None = None
) -> None:
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO chat_local_folders (chat_id, device_id, root_id, root_label, edits_approval_id) VALUES ($1, $2, $3, $4, $5)",
            chat_id,
            device_id,
            ROOT_ID,
            ROOT_LABEL,
            edits_approval_id,
        )


async def share_roots(
    redis_client,
    device_id: str,
    read_only: bool = False,
    allow_commands: bool = False,
) -> None:
    root = {
        "root_id": ROOT_ID,
        "label": ROOT_LABEL,
        "read_only": read_only,
        "allow_commands": allow_commands,
    }
    await redis_client.set(device_roots_key(device_id), json.dumps([root]), ex=90)


def tool_names(llm: GatedRecordingLLM, call: int = 0) -> set[str]:
    return {tool["name"] for tool in llm.calls[call]["tools"]}


def tool_result_text(llm: GatedRecordingLLM, call: int) -> tuple[str, bool]:
    last = llm.calls[call]["messages"][-1]
    block = next(b for b in last["content"] if b["type"] == "tool_result")
    text = "".join(part["text"] for part in block["content"] if part["type"] == "text")
    return text, bool(block.get("is_error"))


async def run_stream(llm, redis_client, model_id: str, chat_id: str):
    app = _build_chat_app(llm, redis_client, model_id)
    async with _client(app) as client:
        return await collect_sse_events(client, chat_id)


class TestLocalTools:
    @pytest.mark.asyncio
    async def test_read_round_trip(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {"name": "local_read_file", "input": {"path": "todo.md"}},
                ),
                ("text", "Your file says hello."),
            ],
            model_id,
        )

        async with online_device(redis_client, device_id, read_ok) as device:
            events = await run_stream(llm, redis_client, model_id, chat_id)

        assert events[-1][0] == "end_of_stream"
        assert {
            "local_list_dir",
            "local_glob",
            "local_grep",
            "local_read_file",
            "local_edit_file",
            "local_write_file",
        } <= tool_names(llm)
        assert 'works in the folder "notes"' in llm.calls[0]["system_prompt"]
        assert len(device.requests) == 1
        request = device.requests[0]
        assert request["chat_id"] == chat_id
        assert request["tool"] == "local_read_file"
        assert request["root_id"] == ROOT_ID
        assert request["input"] == {"path": "todo.md"}
        assert request["approval_id"] is None
        assert tool_result_text(llm, 1) == ("1\thello from disk", False)

    @pytest.mark.asyncio
    async def test_edit_waits_for_approval_and_carries_its_id(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id)
        edit = {"path": "todo.md", "old_text": "hello", "new_text": "goodbye"}
        llm = GatedRecordingLLM(
            [
                ("tool_call", {"name": "local_edit_file", "input": edit}),
                ("text", "Edited."),
            ],
            model_id,
        )

        def edited(request: dict) -> dict:
            return {"ok": True, "content": "Edited todo.md", "error": None}

        async with online_device(redis_client, device_id, edited) as device:
            events = await run_stream(llm, redis_client, model_id, chat_id)
            assert any(event[0] == "approval_required" for event in events)
            assert device.requests == []

            approvals = await ToolApprovalsRepository().list_for_chat(
                chat_id=chat_id,
                approval_type=ToolApprovalType.APPROVAL,
                statuses={ToolApprovalStatus.PENDING},
            )
            assert [a.tool_name for a in approvals] == ["local_edit_file"]
            await ToolApprovalsRepository().update_status(
                approvals[0].id, ToolApprovalStatus.APPROVED
            )

            events = await run_stream(llm, redis_client, model_id, chat_id)

        assert events[-1][0] == "end_of_stream"
        assert len(device.requests) == 1
        assert device.requests[0]["input"] == edit
        assert device.requests[0]["approval_id"] == approvals[0].id
        assert tool_result_text(llm, 1) == ("Edited todo.md", False)

    @pytest.mark.asyncio
    async def test_edits_allowed_for_chat_skip_approval(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, user_id, model_id = seeded_chat
        earlier = await ToolApprovalsRepository().create_pending(
            chat_id=chat_id,
            user_id=user_id,
            tool_name="local_edit_file",
            tool_input={},
            tool_call_id="toolu_earlier",
        )
        await attach_folder(db_pool, chat_id, device_id, edits_approval_id=earlier.id)
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "local_write_file",
                        "input": {"path": "new.md", "content": "hi"},
                    },
                ),
                ("text", "Written."),
            ],
            model_id,
        )

        def written(request: dict) -> dict:
            return {"ok": True, "content": None, "error": None}

        async with online_device(redis_client, device_id, written) as device:
            events = await run_stream(llm, redis_client, model_id, chat_id)

        assert not any(event[0] == "approval_required" for event in events)
        assert [r["approval_id"] for r in device.requests] == [earlier.id]
        assert tool_result_text(llm, 1) == ("Done.", False)

    @pytest.mark.asyncio
    async def test_device_refusal_is_a_tool_error(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        llm = GatedRecordingLLM(
            [
                ("tool_call", {"name": "local_read_file", "input": {"path": ".env"}}),
                ("text", "That file is off limits."),
            ],
            model_id,
        )

        def refuse(request: dict) -> dict:
            return {
                "ok": False,
                "content": None,
                "error": "The app never reads .env files.",
            }

        async with online_device(redis_client, device_id, refuse):
            await run_stream(llm, redis_client, model_id, chat_id)

        assert tool_result_text(llm, 1) == ("The app never reads .env files.", True)

    @pytest.mark.asyncio
    async def test_device_offline(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        llm = GatedRecordingLLM(
            [
                ("tool_call", {"name": "local_list_dir", "input": {}}),
                ("text", "The app isn't open."),
            ],
            model_id,
        )

        events = await run_stream(llm, redis_client, model_id, chat_id)

        assert events[-1][0] == "end_of_stream"
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "isn't connected" in text
        # With no roots reported, the edit tools are still offered.
        assert "local_edit_file" in tool_names(llm)

    @pytest.mark.asyncio
    async def test_timeout(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys, monkeypatch
    ):
        monkeypatch.setattr("tools.local_tool_handler.RESULT_TIMEOUT_SECONDS", 1)
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        llm = GatedRecordingLLM(
            [
                ("tool_call", {"name": "local_glob", "input": {"pattern": "*.md"}}),
                ("text", "The app didn't answer."),
            ],
            model_id,
        )

        async with online_device(
            redis_client, device_id, lambda _request: None
        ) as device:
            await run_stream(llm, redis_client, model_id, chat_id)

        assert len(device.requests) == 1
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "didn't answer within 1 seconds" in text

    @pytest.mark.asyncio
    async def test_read_only_root_has_no_edit_tools(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id, read_only=True)
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id)

        names = tool_names(llm)
        assert "local_read_file" in names
        assert "local_edit_file" not in names
        assert "local_write_file" not in names
        assert "The folder is read-only" in llm.calls[0]["system_prompt"]

    @pytest.mark.asyncio
    async def test_chat_without_folder_has_no_local_tools(
        self, seeded_chat, device_id, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id)

        assert not any(name.startswith("local_") for name in tool_names(llm))
        assert "## Local folder" not in llm.calls[0]["system_prompt"]

    @pytest.mark.asyncio
    async def test_revoked_device_has_no_local_tools(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        async with db_pool.acquire() as conn:
            await conn.execute(
                "UPDATE devices SET revoked_at = NOW() WHERE id = $1", device_id
            )
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id)

        assert not any(name.startswith("local_") for name in tool_names(llm))

    @pytest.mark.asyncio
    async def test_sub_agent_registry_gets_local_tools(
        self, seeded_chat, device_id, db_pool, redis_client
    ):
        """Sub-agents build their tools with the same function as the chat."""
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        app = _build_chat_app(GatedRecordingLLM([], model_id), redis_client, model_id)
        chat = await ChatsRepository().get(chat_id)
        assert chat is not None

        result = await chat_module._build_registry(
            SimpleNamespace(app=app), chat, is_admin=False, loaded_toolsets=set()
        )

        assert result.local_tool_handler is not None
        assert {tool["name"] for tool in result.registry.get_all_tools()} >= {
            "local_read_file",
            "local_edit_file",
        }


DECIDED_AT = "2026-12-14T10:00:00Z"


def ran(request: dict) -> dict:
    return {
        "ok": True,
        "content": "nothing to commit\n\n[Exit code 0, after 0.1 s.]",
        "error": None,
        "command": {
            "decision": "approved",
            "prefix": None,
            "decided_at": DECIDED_AT,
            "exit_code": 0,
        },
    }


def declined(request: dict) -> dict:
    return {
        "ok": False,
        "content": None,
        "error": "The user chose not to run this command",
        "command": {
            "decision": "declined",
            "prefix": None,
            "decided_at": DECIDED_AT,
            "exit_code": None,
        },
    }


def ran_without_decision(request: dict) -> dict:
    return {"ok": True, "content": "done", "error": None, "command": None}


def command_call(command: str) -> tuple[str, dict]:
    return ("tool_call", {"name": "local_run_command", "input": {"command": command}})


class TestLocalCommands:
    @pytest.mark.asyncio
    async def test_commands_are_off_unless_the_folder_allows_them(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id)

        assert "local_run_command" not in tool_names(llm)
        assert "local_run_command" not in llm.calls[0]["system_prompt"]

    @pytest.mark.asyncio
    async def test_the_app_decides_and_the_workspace_records_it(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [command_call("git status"), ("text", "Clean.")], model_id
        )

        async with online_device(redis_client, device_id, ran) as device:
            events = await run_stream(llm, redis_client, model_id, chat_id)

        assert "local_run_command" in tool_names(llm)
        assert "local_run_command" in llm.calls[0]["system_prompt"]
        assert not any(event[0] == "approval_required" for event in events)
        assert events[-1][0] == "end_of_stream"
        assert [r["input"] for r in device.requests] == [{"command": "git status"}]
        assert device.requests[0]["approval_id"] is None
        assert tool_result_text(llm, 1) == (
            "nothing to commit\n\n[Exit code 0, after 0.1 s.]",
            False,
        )
        approvals = await ToolApprovalsRepository().list_for_chat(
            chat_id=chat_id, statuses=set(ToolApprovalStatus)
        )
        assert approvals == []

        [run] = await LocalCommandRunsRepository(db_pool).list_for_chat(chat_id)
        assert (run.user_id, run.device_id, run.root_label, run.command) == (
            user_id,
            device_id,
            ROOT_LABEL,
            "git status",
        )
        assert run.decision == CommandDecisionKind.APPROVED
        assert run.exit_code == 0
        assert run.decided_at.isoformat() == "2026-12-14T10:00:00+00:00"
        assert run.tool_call_id is not None

    @pytest.mark.asyncio
    async def test_a_declined_command_is_recorded(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [command_call("rm -r build"), ("text", "Okay, I won't.")], model_id
        )

        async with online_device(redis_client, device_id, declined):
            await run_stream(llm, redis_client, model_id, chat_id)

        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "chose not to run" in text
        [run] = await LocalCommandRunsRepository(db_pool).list_for_chat(chat_id)
        assert (run.command, run.decision, run.exit_code) == (
            "rm -r build",
            CommandDecisionKind.DECLINED,
            None,
        )

    @pytest.mark.asyncio
    async def test_a_command_result_without_the_apps_decision_is_refused(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM([command_call("ls"), ("text", "Hm.")], model_id)

        async with online_device(redis_client, device_id, ran_without_decision):
            await run_stream(llm, redis_client, model_id, chat_id)

        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "could not be read" in text
        assert await LocalCommandRunsRepository(db_pool).list_for_chat(chat_id) == []

    @pytest.mark.asyncio
    async def test_unanswered_command_is_cancelled_on_the_device(
        self,
        seeded_chat,
        device_id,
        db_pool,
        redis_client,
        redis_keys,
        monkeypatch,
    ):
        monkeypatch.setattr("tools.local_tool_handler.DEVICE_CONFIRM_SECONDS", 0)
        monkeypatch.setattr("tools.local_tool_handler.COMMAND_RESULT_MARGIN_SECONDS", 0)
        monkeypatch.setattr(
            "tools.local_tool_handler.STOPPED_COMMAND_RESULT_SECONDS", 0.2
        )
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "local_run_command",
                        "input": {"command": "sleep 100", "timeout_seconds": 1},
                    },
                ),
                ("text", "It took too long."),
            ],
            model_id,
        )

        async with online_device(
            redis_client, device_id, lambda _request: None
        ) as device:
            await run_stream(llm, redis_client, model_id, chat_id)
            for _ in range(50):
                if device.cancels:
                    break
                await asyncio.sleep(0.05)

        assert device.cancels == [device.requests[0]["id"]]
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "didn't answer within 1 seconds" in text
        assert await LocalCommandRunsRepository(db_pool).list_for_chat(chat_id) == []

    @pytest.mark.asyncio
    async def test_a_command_stopped_after_the_user_approved_it_is_recorded(
        self,
        seeded_chat,
        device_id,
        db_pool,
        redis_client,
        redis_keys,
        monkeypatch,
    ):
        monkeypatch.setattr("tools.local_tool_handler.DEVICE_CONFIRM_SECONDS", 0)
        monkeypatch.setattr("tools.local_tool_handler.COMMAND_RESULT_MARGIN_SECONDS", 0)
        chat_id, _user_id, model_id = seeded_chat
        await attach_folder(db_pool, chat_id, device_id)
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "local_run_command",
                        "input": {"command": "sleep 100", "timeout_seconds": 1},
                    },
                ),
                ("text", "It took too long."),
            ],
            model_id,
        )
        stopped = {
            "ok": True,
            "content": "(no output)\n\n[Stopped by the user, after 1.0 s.]",
            "error": None,
            "command": {
                "decision": "approved",
                "prefix": None,
                "decided_at": DECIDED_AT,
                "exit_code": None,
            },
        }

        async with online_device(
            redis_client, device_id, lambda _request: None, on_cancel=stopped
        ) as device:
            await run_stream(llm, redis_client, model_id, chat_id)

        assert device.cancels == [device.requests[0]["id"]]
        [run] = await LocalCommandRunsRepository(db_pool).list_for_chat(chat_id)
        assert (run.command, run.decision, run.exit_code) == (
            "sleep 100",
            CommandDecisionKind.APPROVED,
            None,
        )
