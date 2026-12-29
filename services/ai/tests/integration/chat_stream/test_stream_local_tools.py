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
from streaming.run import cancel_key
from db import ChatsRepository, MessagesRepository
from db.tool_approvals import (
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client
from tools.local_tool_handler import (
    LocalFolder,
    device_channel_key,
    device_connection_key,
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
    redis_client, device_id: str, respond: Responder
) -> AsyncIterator[FakeDevice]:
    device = FakeDevice(redis_client, device_id, respond)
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
                "DELETE FROM tool_approvals WHERE chat_id = $1", _chat_id
            )
            await conn.execute("DELETE FROM devices WHERE id = $1", device_id)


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


def folder_params(device_id: str) -> dict[str, str]:
    """What the desktop app sends when the chat works in one of its folders."""
    return {"local_device_id": device_id, "local_root_id": ROOT_ID}


async def run_stream(
    llm, redis_client, model_id: str, chat_id: str, folder: str | None = None
):
    app = _build_chat_app(llm, redis_client, model_id)
    async with _client(app) as client:
        return await collect_sse_events(
            client,
            chat_id,
            params=folder_params(folder) if folder is not None else None,
        )


class TestLocalTools:
    @pytest.mark.asyncio
    async def test_read_round_trip(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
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
            events = await run_stream(llm, redis_client, model_id, chat_id, device_id)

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
        assert "approval_id" not in request
        assert tool_result_text(llm, 1) == ("1\thello from disk", False)

    @pytest.mark.asyncio
    async def test_edits_go_to_the_app_which_asks_the_user(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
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
            events = await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert not any(event[0] == "approval_required" for event in events)
        assert events[-1][0] == "end_of_stream"
        assert [r["input"] for r in device.requests] == [edit]
        assert tool_result_text(llm, 1) == ("Edited todo.md", False)
        approvals = await ToolApprovalsRepository().list_for_chat(
            chat_id=chat_id, statuses=set(ToolApprovalStatus)
        )
        assert approvals == []

    @pytest.mark.asyncio
    async def test_a_declined_edit_is_a_tool_error(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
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
                ("text", "Okay."),
            ],
            model_id,
        )

        def declined_edit(request: dict) -> dict:
            return {
                "ok": False,
                "content": None,
                "error": "The user chose not to make this change",
            }

        async with online_device(redis_client, device_id, declined_edit):
            await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert tool_result_text(llm, 1) == (
            "The user chose not to make this change",
            True,
        )

    @pytest.mark.asyncio
    async def test_unanswered_edit_is_cancelled_on_the_device(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys, monkeypatch
    ):
        monkeypatch.setattr("tools.local_tool_handler.RESULT_TIMEOUT_SECONDS", 1)
        monkeypatch.setattr("tools.local_tool_handler.DEVICE_CONFIRM_SECONDS", 0)
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
        edit = {"path": "todo.md", "old_text": "hello", "new_text": "goodbye"}
        llm = GatedRecordingLLM(
            [
                ("tool_call", {"name": "local_edit_file", "input": edit}),
                ("text", "No answer."),
            ],
            model_id,
        )

        async with online_device(
            redis_client, device_id, lambda _request: None
        ) as device:
            await run_stream(llm, redis_client, model_id, chat_id, device_id)
            for _ in range(50):
                if device.cancels:
                    break
                await asyncio.sleep(0.05)

        assert device.cancels == [device.requests[0]["id"]]

    @pytest.mark.asyncio
    async def test_app_closed_mid_command_ends_the_wait(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys, monkeypatch
    ):
        # The app got the request, then closed: its connection is gone and no result comes.
        monkeypatch.setattr("tools.local_tool_handler.DEVICE_GONE_SECONDS", 0)
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {"name": "local_run_command", "input": {"command": "sleep 60"}},
                ),
                ("text", "The app went away."),
            ],
            model_id,
        )

        async with online_device(redis_client, device_id, lambda _request: None):
            await asyncio.wait_for(
                run_stream(llm, redis_client, model_id, chat_id, device_id), timeout=30
            )

        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "disconnected before it answered" in text

    @pytest.mark.asyncio
    async def test_app_restarted_mid_command_ends_the_wait(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, allow_commands=True)
        await redis_client.set(device_connection_key(device_id), "run-1/conn-1", ex=90)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {"name": "local_run_command", "input": {"command": "sleep 60"}},
                ),
                ("text", "The app restarted."),
            ],
            model_id,
        )

        restarts: list[asyncio.Task] = []

        def restart(_request: dict) -> None:
            restarts.append(
                asyncio.create_task(
                    redis_client.set(
                        device_connection_key(device_id), "run-2/conn-2", ex=90
                    )
                )
            )

        async with online_device(redis_client, device_id, restart):
            await asyncio.wait_for(
                run_stream(llm, redis_client, model_id, chat_id, device_id), timeout=30
            )

        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "disconnected before it answered" in text

    @pytest.mark.asyncio
    async def test_device_refusal_is_a_tool_error(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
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
            await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert tool_result_text(llm, 1) == ("The app never reads .env files.", True)

    @pytest.mark.asyncio
    async def test_device_offline(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        # The device announced the folder, then its channel went away.
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM(
            [
                ("tool_call", {"name": "local_list_dir", "input": {}}),
                ("text", "The app isn't open."),
            ],
            model_id,
        )

        events = await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert events[-1][0] == "end_of_stream"
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "isn't connected" in text

    @pytest.mark.asyncio
    async def test_timeout(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys, monkeypatch
    ):
        monkeypatch.setattr("tools.local_tool_handler.RESULT_TIMEOUT_SECONDS", 1)
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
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
            await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert len(device.requests) == 1
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "didn't answer within 1 seconds" in text

    @pytest.mark.asyncio
    async def test_read_only_root_has_no_edit_tools(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, read_only=True)
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id, device_id)

        names = tool_names(llm)
        assert "local_read_file" in names
        assert "local_edit_file" not in names
        assert "local_write_file" not in names
        assert "The folder is read-only" in llm.calls[0]["system_prompt"]

    @pytest.mark.asyncio
    async def test_edit_in_a_read_only_folder_says_why(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        # Earlier turns, before the folder became read-only, can lead the model to call it.
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, read_only=True)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "local_edit_file",
                        "input": {
                            "path": "todo.md",
                            "old_string": "a",
                            "new_string": "b",
                        },
                    },
                ),
                ("text", "It's read-only."),
            ],
            model_id,
        )

        async with online_device(redis_client, device_id, read_ok) as device:
            await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert device.requests == []
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "is read-only in the Omni desktop app" in text

    @pytest.mark.asyncio
    async def test_chat_without_folder_has_no_local_tools(
        self, seeded_chat, device_id, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id)

        assert not any(name.startswith("local_") for name in tool_names(llm))
        assert "## Local folder" not in llm.calls[0]["system_prompt"]

    @pytest.mark.asyncio
    async def test_local_tool_call_without_folder_says_why(
        self, seeded_chat, device_id, redis_client, redis_keys
    ):
        # Earlier turns from the desktop app can lead the model to call one from a browser.
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {"name": "local_read_file", "input": {"path": "todo.md"}},
                ),
                ("text", "Open the app."),
            ],
            model_id,
        )

        async with online_device(redis_client, device_id, read_ok) as device:
            await run_stream(llm, redis_client, model_id, chat_id)

        assert device.requests == []
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "sent without a local folder" in text

    @pytest.mark.asyncio
    async def test_a_folder_the_device_doesnt_announce_is_refused(
        self, seeded_chat, device_id, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            response = await client.get(
                f"/chat/{chat_id}/stream", params=folder_params(device_id)
            )

        assert response.status_code == 409
        assert "isn't sharing this folder" in response.text
        assert llm.calls == []

    @pytest.mark.asyncio
    async def test_a_folder_needs_both_the_device_and_the_root(
        self, seeded_chat, device_id, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        app = _build_chat_app(GatedRecordingLLM([], model_id), redis_client, model_id)

        async with _client(app) as client:
            response = await client.get(
                f"/chat/{chat_id}/stream", params={"local_root_id": ROOT_ID}
            )

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_sub_agent_registry_gets_local_tools(
        self, seeded_chat, device_id, db_pool, redis_client
    ):
        """Sub-agents build their tools with the same function as the chat."""
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
        app = _build_chat_app(GatedRecordingLLM([], model_id), redis_client, model_id)
        chat = await ChatsRepository().get(chat_id)
        assert chat is not None

        result = await chat_module._build_registry(
            SimpleNamespace(app=app),
            chat,
            is_admin=False,
            loaded_toolsets=set(),
            memory_enabled=False,
            local_folder=LocalFolder(device_id=device_id, root_id=ROOT_ID),
            for_subagent=True,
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


async def stored_command(db_pool, chat_id: str) -> tuple[dict, str, bool]:
    """The command's stored tool call input, and its result text and error flag. With the
    app deciding about commands, the chat's messages are the workspace's only record of them.
    """
    messages = [
        m.message for m in await MessagesRepository(db_pool).get_by_chat(chat_id)
    ]
    blocks = [
        block
        for message in messages
        if isinstance(message["content"], list)
        for block in message["content"]
    ]
    [call] = [
        b
        for b in blocks
        if b["type"] == "tool_use" and b["name"] == "local_run_command"
    ]
    [result] = [
        b
        for b in blocks
        if b["type"] == "tool_result" and b["tool_use_id"] == call["id"]
    ]
    [text] = [part["text"] for part in result["content"] if part["type"] == "text"]
    return call["input"], text, result.get("is_error") is True


def command_call(command: str) -> tuple[str, dict]:
    return ("tool_call", {"name": "local_run_command", "input": {"command": command}})


class TestLocalCommands:
    @pytest.mark.asyncio
    async def test_commands_are_off_unless_the_folder_allows_them(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id)
        llm = GatedRecordingLLM([("text", "Hi.")], model_id)

        await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert "local_run_command" not in tool_names(llm)
        assert "local_run_command" not in llm.calls[0]["system_prompt"]

    @pytest.mark.asyncio
    async def test_the_app_decides_and_the_chat_keeps_the_record(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [command_call("git status"), ("text", "Clean.")], model_id
        )

        async with online_device(redis_client, device_id, ran) as device:
            events = await run_stream(llm, redis_client, model_id, chat_id, device_id)

        assert "local_run_command" in tool_names(llm)
        assert "local_run_command" in llm.calls[0]["system_prompt"]
        assert not any(event[0] == "approval_required" for event in events)
        assert events[-1][0] == "end_of_stream"
        assert [r["input"] for r in device.requests] == [{"command": "git status"}]
        assert tool_result_text(llm, 1) == (
            "nothing to commit\n\n[Exit code 0, after 0.1 s.]",
            False,
        )
        approvals = await ToolApprovalsRepository().list_for_chat(
            chat_id=chat_id, statuses=set(ToolApprovalStatus)
        )
        assert approvals == []

        assert await stored_command(db_pool, chat_id) == (
            {"command": "git status"},
            "nothing to commit\n\n[Exit code 0, after 0.1 s.]",
            False,
        )

    @pytest.mark.asyncio
    async def test_a_declined_command_stays_in_the_chat(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [command_call("rm -r build"), ("text", "Okay, I won't.")], model_id
        )

        async with online_device(redis_client, device_id, declined):
            await run_stream(llm, redis_client, model_id, chat_id, device_id)

        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "chose not to run" in text
        command, stored_text, stored_error = await stored_command(db_pool, chat_id)
        assert command == {"command": "rm -r build"}
        assert stored_error
        assert "chose not to run" in stored_text

    @pytest.mark.asyncio
    async def test_a_command_result_without_the_apps_decision_is_refused(
        self, seeded_chat, device_id, db_pool, redis_client, redis_keys
    ):
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM([command_call("ls"), ("text", "Hm.")], model_id)

        async with online_device(redis_client, device_id, ran_without_decision):
            await run_stream(llm, redis_client, model_id, chat_id, device_id)

        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "could not be read" in text

    @pytest.mark.asyncio
    async def test_stop_from_another_worker_cancels_the_command_on_the_device(
        self,
        seeded_chat,
        device_id,
        db_pool,
        redis_client,
        redis_keys,
    ):
        # A Stop handled by another worker only sets the run's cancel flag.
        chat_id, _user_id, model_id = seeded_chat
        await share_roots(redis_client, device_id, allow_commands=True)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "local_run_command",
                        "input": {"command": "sleep 500", "timeout_seconds": 600},
                    },
                ),
                ("text", "Done."),
            ],
            model_id,
        )
        pending: list[asyncio.Task] = []

        def stop_while_running(_request: dict) -> None:
            pending.append(
                asyncio.create_task(redis_client.set(cancel_key(chat_id), "1"))
            )

        async with online_device(redis_client, device_id, stop_while_running) as device:
            await asyncio.wait_for(
                run_stream(llm, redis_client, model_id, chat_id, device_id),
                timeout=30,
            )
            for _ in range(50):
                if device.cancels:
                    break
                await asyncio.sleep(0.05)

        assert device.cancels == [device.requests[0]["id"]]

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
        chat_id, _user_id, model_id = seeded_chat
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
            await run_stream(llm, redis_client, model_id, chat_id, device_id)
            for _ in range(50):
                if device.cancels:
                    break
                await asyncio.sleep(0.05)

        assert device.cancels == [device.requests[0]["id"]]
        text, is_error = tool_result_text(llm, 1)
        assert is_error
        assert "didn't answer within 1 seconds" in text
