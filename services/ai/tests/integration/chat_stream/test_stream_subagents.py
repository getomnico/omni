"""Sub-agents started by the `delegate` tool in a chat stream."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from anthropic.types.message_stream_event import MessageStreamEvent
from ulid import ULID

import routers.chat as chat_module
from db import ChatsRepository, MessagesRepository
from db.chats import OutsideOtherProjects
from db.models import Source
from extensions.registry import set_active_extensions
from providers import SAFE_DEFAULT_CONTEXT_WINDOW_TOKENS, ContextWindowInfo, TokenUsage
from db.tool_approvals import (
    ApprovalSource,
    ToolApproval,
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from streaming.generate import active_path_tool_call_ids
from streaming.run import cancel_key, enqueue_steering_message, run_lock_key
from subagents.models import SubagentRun, SubagentStatus
from subagents.repository import INTERRUPTED_ERROR, SubagentRunsRepository
from subagents.results import INTERRUPTED_BY_USER_ERROR
from tests.fake_extensions import loaded_extensions
from tests.helpers import collect_sse_events, text_response_events, tool_call_events
from tests.integration.chat_stream.support import (
    ScriptedActionHandler,
    _build_chat_app,
    _client,
)
from tests.unit.test_tool_call_events import Recorder
from tools import ToolRegistry, ToolResult
from tools.omni_tool_result import OAuthRequiredPayload
from tools.registry import ToolCallSource

pytestmark = pytest.mark.integration

MAIN = "main"
SUBAGENT_MARKER = "# Working as a sub-agent"
DELEGATE_ID = "toolu_delegate"

Step = Callable[[], Iterable[MessageStreamEvent]]


def text(value: str) -> Step:
    return lambda: text_response_events(value)


def tool(name: str, tool_input: dict[str, Any], tool_id: str) -> Step:
    return lambda: tool_call_events(tool_input, tool_name=name, tool_id=tool_id)


def delegate(*tasks: dict[str, Any], tool_id: str = DELEGATE_ID) -> Step:
    return tool("delegate", {"tasks": list(tasks)}, tool_id)


def search(query: str, tool_id: str) -> Step:
    return tool("search", {"query": query}, tool_id)


class ScriptedLLM:
    """Answers the main chat and each sub-agent from its own script.

    Sub-agents run in parallel, so calls can't be scripted by order. A call
    belongs to a sub-agent when its system prompt has the sub-agent section,
    and to the sub-agent whose instructions open the conversation.
    """

    requires_max_tokens = False
    PERSISTED_BLOCK_EXTRAS: tuple[str, ...] = ()
    supports_citations = False
    provider_type = "test"
    model_name = "scripted"

    def __init__(self, model_record_id: str, scripts: dict[str, list[Step]]) -> None:
        self.model_record_id = model_record_id
        self.scripts = scripts
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.started: dict[str, asyncio.Event] = {
            key: asyncio.Event() for key in scripts
        }
        self.hold: dict[str, asyncio.Event] = {}
        self.wait_for_start: dict[str, str] = {}
        self.fail: dict[str, Exception] = {}
        self.in_flight = 0
        self.max_in_flight = 0

    def calls_for(self, key: str) -> list[dict[str, Any]]:
        return [kwargs for call_key, kwargs in self.calls if call_key == key]

    async def stream_response(self, **kwargs):
        system_prompt = kwargs.get("system_prompt") or ""
        key = (
            kwargs["messages"][0]["content"]
            if SUBAGENT_MARKER in system_prompt
            else MAIN
        )
        index = len(self.calls_for(key))
        self.calls.append((key, json.loads(json.dumps(kwargs))))
        self.started[key].set()
        if key in self.fail:
            raise self.fail[key]

        subagent = key != MAIN
        if subagent:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if key in self.wait_for_start:
                await asyncio.wait_for(
                    self.started[self.wait_for_start[key]].wait(), timeout=5
                )
            if key in self.hold:
                await self.hold[key].wait()
            script = self.scripts[key]
            for event in script[min(index, len(script) - 1)]():
                yield event
        finally:
            if subagent:
                self.in_flight -= 1

    async def health_check(self) -> bool:
        return True

    async def get_context_window_tokens(self):
        return ContextWindowInfo(
            tokens=SAFE_DEFAULT_CONTEXT_WINDOW_TOKENS, source="safe_default"
        )


class FakeSearchHandler:
    def get_tools(self):
        return [
            {
                "name": "search",
                "description": "Search the index",
                "input_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                },
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == "search"

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(self, tool_name: str, tool_input: dict, _context) -> ToolResult:
        query = tool_input["query"]
        return ToolResult(
            content=[
                {
                    "type": "search_result",
                    "source": f"https://docs.test/{query}",
                    "title": f"Notes on {query}",
                    "content": [{"type": "text", "text": f"Facts about {query}."}],
                    "citations": {"enabled": True},
                }
            ]
        )


class FakeDriveUploadHandler:
    """An action that needs a connection until `connected` is set."""

    tool_name = "google_drive__upload"

    def __init__(self) -> None:
        self.connected = False
        self.executions: list[dict] = []

    def get_tools(self):
        return [
            {
                "name": self.tool_name,
                "description": "Upload a file to Drive",
                "input_schema": {"type": "object", "properties": {}},
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == self.tool_name

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def check_oauth_required(self, _tool_name, _tool_input, _context):
        if self.connected:
            return None
        return OAuthRequiredPayload(
            source_id="source-1",
            source_type="google_drive",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )

    async def execute(self, tool_name: str, tool_input: dict, _context) -> ToolResult:
        self.executions.append(tool_input)
        return ToolResult(content=[{"type": "text", "text": "uploaded"}])


@pytest.fixture
def drive_handler() -> FakeDriveUploadHandler:
    return FakeDriveUploadHandler()


@pytest.fixture
def action_handler() -> ScriptedActionHandler:
    return ScriptedActionHandler(
        requires_approval=True,
        results=[ToolResult(content=[{"type": "text", "text": "sent"}])],
    )


@pytest.fixture
def fresh_registries(monkeypatch, action_handler, drive_handler):
    """Each registry build gets its own registry, as the real one does, so the
    chat's `delegate` handler never leaks into a sub-agent."""

    async def build_registry(*_args, **_kwargs):
        search_handler = FakeSearchHandler()
        registry = ToolRegistry()
        registry.register(search_handler)
        registry.register(action_handler)
        registry.register(drive_handler)
        return chat_module.RegistryResult(
            registry=registry,
            always_on_handlers=[search_handler, action_handler, drive_handler],
            connector_handler=None,
            toolsets=[],
            builtin_toolsets=[],
            sources=[
                Source(
                    id="source-1",
                    name="Test source",
                    source_type="gmail",
                    is_active=True,
                    is_deleted=False,
                )
            ],
            search_operators=[],
            sources_fetch_succeeded=True,
        )

    monkeypatch.setattr(chat_module, "_build_registry", build_registry)


async def run_chat(llm: ScriptedLLM, redis_client, model_id: str, chat_id: str):
    app = _build_chat_app(llm, redis_client, model_id)
    async with _client(app) as client:
        return await asyncio.wait_for(collect_sse_events(client, chat_id), timeout=30)


def events_of(events, event_type: str) -> list[dict[str, Any]]:
    return [json.loads(data) for kind, data, _ in events if kind == event_type]


async def delegate_result(chat_id: str, tool_id: str = DELEGATE_ID) -> dict[str, Any]:
    for message in await MessagesRepository().get_active_path(chat_id):
        content = message.message["content"]
        if isinstance(content, str):
            continue
        for block in content:
            if block.get("type") == "tool_result" and block["tool_use_id"] == tool_id:
                return block
    raise AssertionError(f"No result for {tool_id}")


async def subagent_tool_calls(chat_id: str) -> list[dict[str, Any]]:
    calls = []
    for message in await MessagesRepository().get_active_path(chat_id):
        content = message.message["content"]
        if isinstance(content, str):
            continue
        calls.extend(
            block
            for block in content
            if block.get("type") == "tool_use" and block["name"] in SUBAGENT_TOOLS
        )
    return calls


async def reports(chat_id: str) -> dict[str, Any]:
    """Every result the main agent got from its sub-agent tools, as one."""
    content: list[dict[str, Any]] = []
    errors: list[bool] = []
    for call in await subagent_tool_calls(chat_id):
        try:
            result = await delegate_result(chat_id, call["id"])
        except AssertionError:
            continue
        content.extend(result["content"])
        if call["name"] == "wait":
            errors.append(bool(result.get("is_error")))
    return {"content": content, "is_error": any(errors)}


async def unanswered_wait_id(chat_id: str) -> str:
    calls = [
        call for call in await subagent_tool_calls(chat_id) if call["name"] == "wait"
    ]
    last = calls[-1]
    try:
        await delegate_result(chat_id, last["id"])
    except AssertionError:
        return last["id"]
    raise AssertionError("The last wait call has a result")


def result_text(result: dict[str, Any]) -> str:
    return "\n".join(
        block["text"] for block in result["content"] if block["type"] == "text"
    )


async def runs_by_title(chat_id: str) -> dict[str, SubagentRun]:
    return {
        run.title: run for run in await SubagentRunsRepository().list_for_chat(chat_id)
    }


def tool_names(call: dict[str, Any]) -> list[str]:
    return [tool["name"] for tool in call["tools"]]


def end_reason(events) -> str:
    kind, data, _ = events[-1]
    assert kind == "end_of_stream"
    return json.loads(data)["reason"]


async def run_approvals(run: SubagentRun) -> list[ToolApproval]:
    return await ToolApprovalsRepository().list_for_run(run.id, set(ToolApprovalStatus))


def send_and_look_up(main_after: list[Step]) -> dict[str, list[Step]]:
    """A `delegate` call where one sub-agent sends an email, which needs
    approval, and the other only searches."""
    return {
        MAIN: [
            delegate(
                {"title": "Send", "instructions": "Send the email"},
                {"title": "Look up", "instructions": "Look it up"},
            ),
            *main_after,
        ],
        "Send the email": [
            tool("gmail__send_email", {"to": "pat@example.com"}, "toolu_send"),
            text("Sent it."),
        ],
        "Look it up": [
            search("acme", "toolu_a1"),
            text("Acme renews in March."),
        ],
    }


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestDelegate:
    async def test_tasks_run_in_parallel_and_answer_cites_their_sources(
        self, seeded_chat, redis_client, db_pool
    ):
        chat_id, user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "Acme", "instructions": "Research Acme"},
                        {"title": "Globex", "instructions": "Research Globex"},
                    ),
                    text("Both renew in March."),
                ],
                "Research Acme": [
                    search("acme", "toolu_a1"),
                    text("Acme renews in March [citation:1]."),
                ],
                "Research Globex": [
                    search("globex", "toolu_g1"),
                    text("Globex renews in March [citation:1]."),
                ],
            },
        )
        # Each sub-agent's first model call waits until the other's has started,
        # which only finishes if they run at the same time.
        llm.wait_for_start = {
            "Research Acme": "Research Globex",
            "Research Globex": "Research Acme",
        }

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert events[-1][0] == "end_of_stream"
        started = events_of(events, "subagent_started")
        assert {event["title"] for event in started} == {"Acme", "Globex"}
        assert all(event["tool_call_id"] == DELEGATE_ID for event in started)
        steps = events_of(events, "subagent_step")
        assert [step["kind"] for step in steps].count("tool_call") == 2
        assert {step["summary"] for step in steps if step["kind"] == "tool_call"} == {
            "acme",
            "globex",
        }
        finished = events_of(events, "subagent_finished")
        assert {event["status"] for event in finished} == {"completed"}

        started_result = result_text(await delegate_result(chat_id))
        assert "Started 2 sub-agent(s)" in started_result
        result = await reports(chat_id)
        assert result["is_error"] is False
        assert "Acme renews in March" in result_text(result)
        assert "Globex renews in March" in result_text(result)
        cited = [
            block["source"]
            for block in result["content"]
            if block["type"] == "search_result"
        ]
        assert sorted(cited) == ["https://docs.test/acme", "https://docs.test/globex"]

        # The main model gets the sub-agents' sources as citable results.
        final_call = llm.calls_for(MAIN)[-1]
        assert "Notes on acme" in json.dumps(final_call["messages"])

        # Sub-agents never see the conversation or the sub-agent tools.
        for key in ("Research Acme", "Research Globex"):
            first_call = llm.calls_for(key)[0]
            assert first_call["messages"][0] == {"role": "user", "content": key}
            assert "delegate" not in tool_names(first_call)
            # A sub-agent's wait is its own: it waits on the main agent.
            [own_wait] = [
                tool for tool in first_call["tools"] if tool["name"] == "wait"
            ]
            assert "main agent" in own_wait["description"]

        runs = await runs_by_title(chat_id)
        delegate_message = next(
            message
            for message in await MessagesRepository().get_active_path(chat_id)
            if DELEGATE_ID in json.dumps(message.message)
            and message.message["role"] == "assistant"
        )
        for run in runs.values():
            assert run.status == SubagentStatus.COMPLETED
            assert run.message_id == delegate_message.id
            assert run.model_id == model_id
            assert run.input_tokens > 0
            assert run.finished_at is not None
            assert [message["role"] for message in run.transcript] == [
                "user",
                "assistant",
                "user",
                "assistant",
            ]

        # Sub-agents live in agent_runs, outside the background agents queue.
        async with db_pool.acquire() as conn:
            stored = await conn.fetch(
                "SELECT id, trigger_type, agent_id, claim_token, lease_expires_at, "
                "transcript_chat_id "
                "FROM agent_runs "
                "WHERE chat_id = $1",
                chat_id,
            )
        assert len(stored) == 2
        for row in stored:
            assert row["trigger_type"] == "subagent"
            assert row["agent_id"] is None
            assert row["claim_token"] is None
            assert row["lease_expires_at"] is None

        # Each has a chat of its own that nothing lists or opens.
        transcripts = {run.id: run.transcript for run in runs.values()}
        chats = ChatsRepository()
        for row in stored:
            messages = await MessagesRepository().get_active_path(
                row["transcript_chat_id"]
            )
            assert [m.message for m in messages] == transcripts[row["id"]]
            assert await chats.get(row["transcript_chat_id"]) is None
        listed = await chats.list_recent(user_id, 10, OutsideOtherProjects())
        assert [chat.chat_id for chat in listed] == [chat_id]

        run_ids = {run.id for run in runs.values()}
        rows = []
        for _ in range(50):
            async with db_pool.acquire() as conn:
                rows = await conn.fetch(
                    "SELECT purpose, user_id, agent_run_id FROM token_usage_events "
                    "WHERE chat_id = $1 AND purpose = 'subagent'",
                    chat_id,
                )
            if len(rows) == 4:
                break
            await asyncio.sleep(0.1)
        assert len(rows) == 4
        assert {row["agent_run_id"].strip() for row in rows} == run_ids
        assert {row["user_id"] for row in rows} == {user_id}

    async def test_model_choice_falls_back_to_the_chat_model(
        self, seeded_chat, redis_client, db_pool
    ):
        chat_id, _user_id, model_id = seeded_chat
        provider_id = str(ULID())
        other_model_id = str(ULID())
        async with db_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO model_providers (id, name, provider_type, config) VALUES ($1, $2, $3, $4)",
                provider_id,
                "Other provider",
                "anthropic",
                "{}",
            )
            await conn.execute(
                "INSERT INTO models (id, model_provider_id, model_id, display_name, is_default) VALUES ($1, $2, $3, $4, $5)",
                other_model_id,
                provider_id,
                "other-model",
                "Other Model",
                False,
            )
        try:
            llm = ScriptedLLM(
                model_id,
                {
                    MAIN: [
                        delegate(
                            {
                                "title": "Picked",
                                "instructions": "Use the other model",
                                "model": other_model_id,
                            },
                            {
                                "title": "Unknown",
                                "instructions": "Use a model that doesn't exist",
                                "model": "no-such-model",
                            },
                        ),
                        text("Done."),
                    ],
                    "Use the other model": [text("Report one.")],
                    "Use a model that doesn't exist": [text("Report two.")],
                },
            )

            await run_chat(llm, redis_client, model_id, chat_id)

            description = next(
                tool["description"]
                for tool in llm.calls_for(MAIN)[0]["tools"]
                if tool["name"] == "delegate"
            )
            assert f"`{other_model_id}`: Other Model" in description
            assert f"`{model_id}`: Stream Test Model (this chat's model)" in description
            assert llm.calls_for("Use the other model")[0]["model"] == other_model_id
            assert (
                llm.calls_for("Use a model that doesn't exist")[0]["model"] == model_id
            )
            runs = await runs_by_title(chat_id)
            assert runs["Picked"].model_id == other_model_id
            assert runs["Unknown"].model_id == model_id
        finally:
            async with db_pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM token_usage_events WHERE model_id = $1", other_model_id
                )
                await conn.execute("DELETE FROM models WHERE id = $1", other_model_id)
                await conn.execute(
                    "DELETE FROM model_providers WHERE id = $1", provider_id
                )

    async def test_tools_allowlist_limits_what_a_subagent_can_call(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {
                            "title": "Search only",
                            "instructions": "Only search",
                            "tools": ["search"],
                        }
                    ),
                    text("Done."),
                ],
                "Only search": [
                    tool("gmail__send_email", {}, "toolu_send"),
                    text("I could not send it."),
                ],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        calls = llm.calls_for("Only search")
        # A sub-agent can always talk to the main agent.
        assert tool_names(calls[0]) == [
            "search",
            "send_message",
            "wait",
        ]
        tool_result = calls[1]["messages"][-1]["content"][0]
        assert tool_result["is_error"] is True
        assert "not available" in tool_result["content"][0]["text"]
        assert action_handler.executions == []
        runs = await runs_by_title(chat_id)
        assert runs["Search only"].allowed_tools == ["search"]

    async def test_empty_tools_list_allows_every_tool(self, seeded_chat, redis_client):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {
                            "title": "Any tool",
                            "instructions": "Use anything",
                            "tools": [],
                        }
                    ),
                    text("Done."),
                ],
                "Use anything": [text("Found it.")],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        [call] = llm.calls_for("Use anything")
        assert "search" in tool_names(call)
        runs = await runs_by_title(chat_id)
        assert runs["Any tool"].allowed_tools is None

    async def test_one_failing_subagent_does_not_fail_the_others(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "Broken", "instructions": "This one breaks"},
                        {"title": "Fine", "instructions": "This one works"},
                    ),
                    text("Done."),
                ],
                "This one breaks": [text("never sent")],
                "This one works": [text("Here is the report.")],
            },
        )
        llm.fail["This one breaks"] = RuntimeError("provider exploded")

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert events[-1][0] == "end_of_stream"
        result = await reports(chat_id)
        assert "Here is the report." in result_text(result)
        assert "provider exploded" in result_text(result)
        runs = await runs_by_title(chat_id)
        assert runs["Broken"].status == SubagentStatus.FAILED
        assert runs["Fine"].status == SubagentStatus.COMPLETED

    async def test_result_is_an_error_only_when_every_subagent_failed(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "One", "instructions": "First"},
                        {"title": "Two", "instructions": "Second"},
                    ),
                    text("Both failed."),
                ],
                "First": [text("never")],
                "Second": [text("never")],
            },
        )
        llm.fail["First"] = RuntimeError("down")
        llm.fail["Second"] = RuntimeError("down")

        await run_chat(llm, redis_client, model_id, chat_id)

        assert (await reports(chat_id))["is_error"] is True

    async def test_usage_gate_refusal_stops_subagents(
        self, seeded_chat, redis_client, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Gated", "instructions": "Do the work"}),
                    text("The sub-agent hit a limit."),
                ],
                "Do the work": [text("never")],
            },
        )
        app = _build_chat_app(llm, redis_client, model_id)
        async with (
            loaded_extensions(monkeypatch, app.state, "SubagentDenyingExtension"),
            _client(app) as client,
        ):
            events = await asyncio.wait_for(
                collect_sse_events(client, chat_id), timeout=30
            )

        assert events[-1][0] == "end_of_stream"
        assert llm.calls_for("Do the work") == []
        runs = await runs_by_title(chat_id)
        assert runs["Gated"].status == SubagentStatus.FAILED
        assert "Usage limit reached" in (runs["Gated"].error or "")

    async def test_stop_ends_all_subagents(self, seeded_chat, redis_client):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "Slow one", "instructions": "Take forever"},
                        {"title": "Slow two", "instructions": "Also take forever"},
                    ),
                    text("never"),
                ],
                "Take forever": [text("never")],
                "Also take forever": [text("never")],
            },
        )
        llm.hold = {
            "Take forever": asyncio.Event(),
            "Also take forever": asyncio.Event(),
        }
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream = asyncio.create_task(collect_sse_events(client, chat_id))
            await asyncio.wait_for(llm.started["Take forever"].wait(), timeout=10)
            await asyncio.wait_for(llm.started["Also take forever"].wait(), timeout=10)
            await redis_client.set(cancel_key(chat_id), "1", ex=30)
            stopped_at = asyncio.get_running_loop().time()
            events = await asyncio.wait_for(stream, timeout=10)
            elapsed = asyncio.get_running_loop().time() - stopped_at

        assert elapsed < 3
        assert events[-1][0] == "end_of_stream"
        assert {
            event["status"] for event in events_of(events, "subagent_finished")
        } == {"stopped"}
        runs = await runs_by_title(chat_id)
        assert {run.status for run in runs.values()} == {SubagentStatus.STOPPED}
        assert len(llm.calls_for(MAIN)) <= 2


def wait(tool_id: str, **tool_input: Any) -> Step:
    return tool("wait", tool_input, tool_id)


def releasing(event: asyncio.Event, step: Step) -> Step:
    """A main-agent step that first lets a held sub-agent go on."""

    def run() -> Iterable[MessageStreamEvent]:
        event.set()
        return step()

    return run


SUBAGENT_TOOLS = {"delegate", "wait", "send_message"}


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestBackgroundSubagents:
    async def test_wait_returns_each_report_as_its_subagent_finishes(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        slow = asyncio.Event()
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "Fast", "instructions": "Be quick"},
                        {"title": "Slow", "instructions": "Take a while"},
                    ),
                    wait("toolu_w1"),
                    releasing(slow, wait("toolu_w2")),
                    text("Both are done."),
                ],
                "Be quick": [text("Fast report.")],
                "Take a while": [text("Slow report.")],
            },
        )
        llm.hold = {"Take a while": slow}

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        first = result_text(await delegate_result(chat_id, "toolu_w1"))
        assert "Fast report." in first
        assert "Slow report." not in first
        assert "Still working:" in first
        assert "- Slow (" in first
        second = result_text(await delegate_result(chat_id, "toolu_w2"))
        assert "Slow report." in second
        assert "Fast report." not in second

        main_calls = llm.calls_for(MAIN)
        assert len(main_calls) == 4
        # While sub-agents are live the main agent only gets the sub-agent
        # tools; once they're done, everything comes back.
        assert set(tool_names(main_calls[1])) == SUBAGENT_TOOLS
        assert set(tool_names(main_calls[2])) == SUBAGENT_TOOLS
        assert "search" in tool_names(main_calls[3])
        assert "search" in tool_names(main_calls[0])

    async def test_wait_can_name_the_subagents_it_waits_on(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        slow = asyncio.Event()
        llm = ScriptedLLM(model_id, {})

        def wait_on_slow() -> Iterable[MessageStreamEvent]:
            history = json.dumps(llm.calls_for(MAIN)[-1]["messages"])
            match = re.search(r"- Slow \(([^)]+)\)", history)
            assert match is not None
            return tool_call_events(
                {"subagent_ids": [match.group(1)]}, tool_name="wait", tool_id="toolu_w1"
            )

        llm.scripts.update(
            {
                MAIN: [
                    delegate(
                        {"title": "Fast", "instructions": "Be quick"},
                        {"title": "Slow", "instructions": "Take a while"},
                    ),
                    wait_on_slow,
                    text("Both are done."),
                ],
                "Be quick": [text("Fast report.")],
                "Take a while": [text("Slow report.")],
            }
        )
        llm.started = {key: asyncio.Event() for key in llm.scripts}
        llm.hold = {"Take a while": slow}

        async def release_slow_after_fast_finishes() -> None:
            await llm.started["Be quick"].wait()
            await asyncio.sleep(0.5)
            slow.set()

        releaser = asyncio.create_task(release_slow_after_fast_finishes())
        events = await run_chat(llm, redis_client, model_id, chat_id)
        await releaser

        assert end_reason(events) == "completed"
        # Fast finishing first didn't end a wait that named only Slow, and the
        # result still carries Fast's report.
        result = result_text(await delegate_result(chat_id, "toolu_w1"))
        assert "Slow report." in result
        assert "Fast report." in result
        assert len(llm.calls_for(MAIN)) == 3

    async def test_wait_on_an_unknown_subagent_is_refused(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Only", "instructions": "do it"}),
                    wait("toolu_bad", subagent_ids=["nope"]),
                    wait("toolu_w1"),
                    text("Done."),
                ],
                "do it": [text("The report.")],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        refused = await delegate_result(chat_id, "toolu_bad")
        assert refused["is_error"] is True
        assert "No sub-agent has the id nope" in result_text(refused)
        assert "The report." in result_text(await delegate_result(chat_id, "toolu_w1"))

    async def test_other_tools_are_refused_while_subagents_run(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        hold = asyncio.Event()
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Held", "instructions": "Wait here"}),
                    search("acme", "toolu_search"),
                    releasing(hold, wait("toolu_w1")),
                    text("Done."),
                ],
                "Wait here": [text("Held report.")],
            },
        )
        llm.hold = {"Wait here": hold}

        await run_chat(llm, redis_client, model_id, chat_id)

        refused = await delegate_result(chat_id, "toolu_search")
        assert refused["is_error"] is True
        assert "can't run while sub-agents are running" in result_text(refused)
        assert "Held report." in result_text(await delegate_result(chat_id, "toolu_w1"))

    async def test_wait_with_no_timeout_left_reports_progress(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        hold = asyncio.Event()
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Held", "instructions": "Wait here"}),
                    wait("toolu_w0", timeout_seconds=0),
                    releasing(hold, wait("toolu_w1")),
                    text("Done."),
                ],
                "Wait here": [search("acme", "toolu_a1"), text("Held report.")],
            },
        )
        llm.hold = {"Wait here": hold}

        await run_chat(llm, redis_client, model_id, chat_id)

        status = result_text(await delegate_result(chat_id, "toolu_w0"))
        assert "Nothing new in that time." in status
        assert "- Held (" in status
        assert "Held report." in result_text(await delegate_result(chat_id, "toolu_w1"))

    async def test_more_subagents_can_start_while_others_run(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        hold = asyncio.Event()
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "First", "instructions": "first"}),
                    delegate(
                        {"title": "Second", "instructions": "second"},
                        tool_id="toolu_delegate_2",
                    ),
                    releasing(hold, wait("toolu_w1")),
                    text("Done."),
                ],
                "first": [text("First report.")],
                "second": [text("Second report.")],
            },
        )
        llm.hold = {"first": hold}

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        second = await delegate_result(chat_id, "toolu_delegate_2")
        assert second["is_error"] is False
        assert "Started 1 sub-agent(s)" in result_text(second)
        body = result_text(await reports(chat_id))
        assert "First report." in body
        assert "Second report." in body
        runs = await runs_by_title(chat_id)
        assert {run.status for run in runs.values()} == {SubagentStatus.COMPLETED}

    async def test_ending_the_turn_early_waits_for_the_subagents(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Only", "instructions": "do it"}),
                    text("Working on it."),
                    text("Here is the answer."),
                ],
                "do it": [text("The report.")],
            },
        )

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        messages = [
            message.message
            for message in await MessagesRepository().get_active_path(chat_id)
        ]
        roles = [message["role"] for message in messages]
        assert all(a != b for a, b in zip(roles, roles[1:], strict=False))
        early = next(
            message
            for message in messages
            if message["role"] == "assistant"
            and "Working on it." in json.dumps(message)
        )
        [auto_wait] = [
            block for block in early["content"] if block["type"] == "tool_use"
        ]
        assert auto_wait["name"] == "wait"
        assert "The report." in result_text(
            await delegate_result(chat_id, auto_wait["id"])
        )
        assert "The report." in json.dumps(llm.calls_for(MAIN)[-1]["messages"])

    async def test_steering_message_ends_a_wait(self, seeded_chat, redis_client):
        chat_id, _user_id, model_id = seeded_chat
        hold = asyncio.Event()
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Held", "instructions": "Wait here"}),
                    wait("toolu_w1"),
                    releasing(hold, wait("toolu_w2")),
                    text("Done."),
                ],
                "Wait here": [text("Held report.")],
            },
        )
        llm.hold = {"Wait here": hold}
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream = asyncio.create_task(collect_sse_events(client, chat_id))
            await asyncio.wait_for(llm.started["Wait here"].wait(), timeout=10)
            for _ in range(100):
                if len(llm.calls_for(MAIN)) >= 2:
                    break
                await asyncio.sleep(0.05)
            assert (
                await enqueue_steering_message(
                    redis_client,
                    chat_id,
                    str(ULID()),
                    {"role": "user", "content": "Also check Globex"},
                )
                == "accepted"
            )
            events = await asyncio.wait_for(stream, timeout=20)

        assert end_reason(events) == "completed"
        first = result_text(await delegate_result(chat_id, "toolu_w1"))
        assert "The user sent a new message" in first
        third_call = json.dumps(llm.calls_for(MAIN)[2]["messages"])
        assert "Also check Globex" in third_call
        assert "Held report." in result_text(await delegate_result(chat_id, "toolu_w2"))


def send_message_to(llm: ScriptedLLM, title: str, text: str, tool_id: str) -> Step:
    """A main-agent `send_message` call to the sub-agent with this title,
    using the id the main agent was told when it started."""

    def run() -> Iterable[MessageStreamEvent]:
        history = json.dumps(llm.calls_for(MAIN)[-1]["messages"])
        match = re.search(rf"- {re.escape(title)} \(([^)]+)\)", history)
        assert match is not None, f"No id for {title} in the main agent's history"
        return tool_call_events(
            {"subagent_id": match.group(1), "text": text},
            tool_name="send_message",
            tool_id=tool_id,
        )

    return run


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestMessages:
    async def test_subagent_question_wakes_the_main_agent_and_gets_an_answer(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, {})
        llm.scripts.update(
            {
                MAIN: [
                    delegate({"title": "Ask", "instructions": "Ask first"}),
                    wait("toolu_w1"),
                    send_message_to(llm, "Ask", "Use the EU numbers.", "toolu_ms"),
                    wait("toolu_w2"),
                    text("Done."),
                ],
                "Ask first": [
                    tool("send_message", {"text": "Which region?"}, "toolu_q"),
                    tool("wait", {}, "toolu_wm"),
                    text("EU report."),
                ],
            }
        )
        llm.started = {key: asyncio.Event() for key in llm.scripts}

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        woke = result_text(await delegate_result(chat_id, "toolu_w1"))
        assert "## Message from Ask (" in woke
        assert "Which region?" in woke
        sent = await delegate_result(chat_id, "toolu_ms")
        assert sent["is_error"] is False
        assert "Use the EU numbers." in json.dumps(
            llm.calls_for("Ask first")[-1]["messages"]
        )
        assert "EU report." in result_text(await delegate_result(chat_id, "toolu_w2"))
        assert [
            json.loads(data)["text"]
            for kind, data, _ in events
            if kind == "subagent_message"
        ] == ["Use the EU numbers."]

    async def test_main_agent_learns_a_subagent_is_waiting_for_it(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, {})
        llm.scripts.update(
            {
                MAIN: [
                    delegate({"title": "Blocked", "instructions": "Need a go"}),
                    wait("toolu_w1"),
                    send_message_to(llm, "Blocked", "Go ahead.", "toolu_ms"),
                    wait("toolu_w2"),
                    text("Done."),
                ],
                "Need a go": [
                    tool("wait", {"timeout_seconds": 20}, "toolu_wm"),
                    text("Went ahead."),
                ],
            }
        )
        llm.started = {key: asyncio.Event() for key in llm.scripts}

        await run_chat(llm, redis_client, model_id, chat_id)

        woke = result_text(await delegate_result(chat_id, "toolu_w1"))
        assert "- Blocked (" in woke
        assert "waiting for a message from you" in woke
        reply = llm.calls_for("Need a go")[1]["messages"][-1]["content"][0]
        assert "Go ahead." in json.dumps(reply)
        assert "Went ahead." in result_text(await delegate_result(chat_id, "toolu_w2"))

    async def test_message_reaches_a_subagent_between_steps(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        hold = asyncio.Event()
        llm = ScriptedLLM(model_id, {})
        llm.scripts.update(
            {
                MAIN: [
                    delegate({"title": "Look", "instructions": "Look it up"}),
                    send_message_to(llm, "Look", "Focus on Globex.", "toolu_ms"),
                    releasing(hold, wait("toolu_w1")),
                    text("Done."),
                ],
                "Look it up": [search("acme", "toolu_a1"), text("Globex report.")],
            }
        )
        llm.started = {key: asyncio.Event() for key in llm.scripts}
        llm.hold = {"Look it up": hold}

        await run_chat(llm, redis_client, model_id, chat_id)

        first, second = llm.calls_for("Look it up")
        assert "Focus on Globex." not in json.dumps(first["messages"])
        assert {
            "role": "user",
            "content": "Message from the main agent:\n\nFocus on Globex.",
        } in second["messages"]
        assert "send_message" in tool_names(second)
        assert "Globex report." in result_text(
            await delegate_result(chat_id, "toolu_w1")
        )

    async def test_message_to_an_unknown_or_finished_subagent_is_refused(
        self, seeded_chat, redis_client
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, {})
        llm.scripts.update(
            {
                MAIN: [
                    delegate({"title": "Quick", "instructions": "be quick"}),
                    tool(
                        "send_message",
                        {"subagent_id": "nope", "text": "hi"},
                        "toolu_unknown",
                    ),
                    wait("toolu_w1"),
                    send_message_to(llm, "Quick", "One more thing", "toolu_late"),
                    text("Done."),
                ],
                "be quick": [text("Quick report.")],
            }
        )
        llm.started = {key: asyncio.Event() for key in llm.scripts}

        await run_chat(llm, redis_client, model_id, chat_id)

        unknown = await delegate_result(chat_id, "toolu_unknown")
        assert unknown["is_error"] is True
        assert "No sub-agent has the id nope" in result_text(unknown)
        late = await delegate_result(chat_id, "toolu_late")
        assert late["is_error"] is True
        assert "isn't running" in result_text(late)

    async def test_messages_per_subagent_are_limited(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.channel.SUBAGENT_MAX_MESSAGES", 1)
        chat_id, _user_id, model_id = seeded_chat
        hold = asyncio.Event()
        llm = ScriptedLLM(model_id, {})
        llm.scripts.update(
            {
                MAIN: [
                    delegate({"title": "Held", "instructions": "Wait here"}),
                    send_message_to(llm, "Held", "First", "toolu_m1"),
                    send_message_to(llm, "Held", "Second", "toolu_m2"),
                    releasing(hold, wait("toolu_w1")),
                    text("Done."),
                ],
                "Wait here": [text("Held report.")],
            }
        )
        llm.started = {key: asyncio.Event() for key in llm.scripts}
        llm.hold = {"Wait here": hold}

        await run_chat(llm, redis_client, model_id, chat_id)

        assert (await delegate_result(chat_id, "toolu_m1"))["is_error"] is False
        refused = await delegate_result(chat_id, "toolu_m2")
        assert refused["is_error"] is True
        assert "which is the limit" in result_text(refused)


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestFailures:
    async def test_a_failed_save_still_ends_the_subagent_and_the_chat_run(
        self, seeded_chat, redis_client, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat

        async def failing_finish(*_args, **_kwargs):
            raise ConnectionError("database went away")

        monkeypatch.setattr(SubagentRunsRepository, "finish", failing_finish)
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Doomed", "instructions": "do it"}),
                    wait("toolu_w1"),
                    text("Done."),
                ],
                "do it": [text("The report.")],
            },
        )

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        result = await delegate_result(chat_id, "toolu_w1")
        assert result["is_error"] is True
        assert "saving its result failed" in result_text(result)
        [finished] = events_of(events, "subagent_finished")
        assert finished["status"] == "failed"


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestApprovalsInSubagents:
    async def _pause_on_send(self, llm, redis_client, model_id, chat_id):
        events = await run_chat(llm, redis_client, model_id, chat_id)
        assert end_reason(events) == "approval_required"
        runs = await runs_by_title(chat_id)
        assert runs["Send"].status == SubagentStatus.WAITING_FOR_APPROVAL
        assert runs["Look up"].status == SubagentStatus.COMPLETED
        wait_id = await unanswered_wait_id(chat_id)
        [approval] = await run_approvals(runs["Send"])
        assert approval.chat_tool_call_id == wait_id
        return events, runs, approval

    async def test_paused_subagent_continues_after_approval(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, send_and_look_up([text("All done.")]))

        events, runs, approval = await self._pause_on_send(
            llm, redis_client, model_id, chat_id
        )

        [card] = events_of(events, "approval_required")
        wait_id = await unanswered_wait_id(chat_id)
        assert card["tool_call_id"] == wait_id
        assert card["tool_name"] == "gmail__send_email"
        assert card["agent_run_id"] == runs["Send"].id
        assert card["subagent_title"] == "Send"
        assert card["approvals"][0]["approval_id"] == approval.id
        assert [event["run_id"] for event in events_of(events, "subagent_waiting")] == [
            runs["Send"].id
        ]
        assert approval.status == ToolApprovalStatus.PENDING
        assert approval.tool_call_id == "toolu_send"
        assert approval.chat_tool_call_id == wait_id
        assert runs["Send"].waiting_tool_call_id == wait_id
        assert action_handler.executions == []
        # A reload finds the approval through the chat's own wait call.
        active_ids = await active_path_tool_call_ids(MessagesRepository(), chat_id)
        assert [
            pending.id
            for pending in await ToolApprovalsRepository().list_for_chat(
                chat_id=chat_id,
                statuses={ToolApprovalStatus.PENDING},
                active_tool_call_ids=active_ids,
            )
        ] == [approval.id]

        await ToolApprovalsRepository().update_status(
            approval.id, ToolApprovalStatus.APPROVED, user_id
        )
        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        assert action_handler.executions == [{"to": "pat@example.com"}]
        assert len(llm.calls_for("Look it up")) == 2
        send_calls = llm.calls_for("Send the email")
        assert len(send_calls) == 2
        assert send_calls[1]["messages"][-1]["content"][0]["content"] == [
            {"type": "text", "text": "sent"}
        ]
        assert [
            (event["title"], event["resumed"])
            for event in events_of(events, "subagent_started")
        ] == [("Send", True)]
        assert "Sent it." in result_text(await delegate_result(chat_id, wait_id))
        result = await reports(chat_id)
        assert result["is_error"] is False
        assert "Acme renews in March." in result_text(result)
        runs = await runs_by_title(chat_id)
        assert {run.status for run in runs.values()} == {SubagentStatus.COMPLETED}
        assert [message["role"] for message in runs["Send"].transcript] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        [approval] = await run_approvals(runs["Send"])
        assert approval.status == ToolApprovalStatus.COMPLETED

    async def test_denied_action_is_not_run(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, user_id, model_id = seeded_chat
        scripts = send_and_look_up([text("The email wasn't sent.")])
        scripts["Send the email"][1] = text("The user denied sending it.")
        llm = ScriptedLLM(model_id, scripts)
        _events, _runs, approval = await self._pause_on_send(
            llm, redis_client, model_id, chat_id
        )

        await ToolApprovalsRepository().update_status(
            approval.id, ToolApprovalStatus.DENIED, user_id
        )
        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        assert action_handler.executions == []
        denial = llm.calls_for("Send the email")[1]["messages"][-1]["content"][0]
        assert denial["is_error"] is True
        assert "denied" in denial["content"][0]["text"]
        result_body = result_text(await reports(chat_id))
        assert "The user denied sending it." in result_body
        assert "Acme renews in March." in result_body

    async def test_paused_subagent_continues_after_connecting(
        self, seeded_chat, redis_client, drive_handler
    ):
        chat_id, user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Upload", "instructions": "Upload the file"}),
                    text("Uploaded."),
                ],
                "Upload the file": [
                    tool("google_drive__upload", {}, "toolu_upload"),
                    text("The file is in Drive."),
                ],
            },
        )

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "oauth_required"
        [card] = events_of(events, "oauth_required")
        assert card["tool_call_id"] == await unanswered_wait_id(chat_id)
        assert card["subagent_title"] == "Upload"
        assert card["source_id"] == "source-1"
        runs = await runs_by_title(chat_id)
        assert runs["Upload"].status == SubagentStatus.WAITING_FOR_APPROVAL
        [oauth] = await run_approvals(runs["Upload"])
        assert oauth.approval_type == ToolApprovalType.OAUTH
        assert drive_handler.executions == []

        drive_handler.connected = True
        await ToolApprovalsRepository().update_status(
            oauth.id, ToolApprovalStatus.APPROVED, user_id
        )
        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        assert drive_handler.executions == [{}]
        assert "The file is in Drive." in result_text(await reports(chat_id))
        runs = await runs_by_title(chat_id)
        assert runs["Upload"].status == SubagentStatus.COMPLETED
        [oauth] = await run_approvals(runs["Upload"])
        assert oauth.status == ToolApprovalStatus.COMPLETED

    async def test_steering_while_paused_interrupts_the_paused_subagent(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, send_and_look_up([text("Okay, skipping it.")]))
        _events, _runs, approval = await self._pause_on_send(
            llm, redis_client, model_id, chat_id
        )

        await redis_client.set(run_lock_key(chat_id), "open")
        assert (
            await enqueue_steering_message(
                redis_client,
                chat_id,
                str(ULID()),
                {"role": "user", "content": "Don't send it after all"},
            )
            == "accepted"
        )
        await redis_client.delete(run_lock_key(chat_id))
        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        assert action_handler.executions == []
        result_body = result_text(await reports(chat_id))
        assert "Acme renews in March." in result_body
        assert INTERRUPTED_BY_USER_ERROR in result_body
        runs = await runs_by_title(chat_id)
        assert runs["Send"].status == SubagentStatus.STOPPED
        assert runs["Send"].error == INTERRUPTED_BY_USER_ERROR
        assert runs["Look up"].status == SubagentStatus.COMPLETED
        [approval] = await run_approvals(runs["Send"])
        assert approval.status == ToolApprovalStatus.EXPIRED
        assert len(llm.calls_for("Send the email")) == 1
        final_messages = llm.calls_for(MAIN)[-1]["messages"]
        assert "Don't send it after all" in json.dumps(final_messages[-1])

    async def test_new_message_while_paused_interrupts_the_paused_subagent(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, send_and_look_up([text("Sure.")]))
        _events, _runs, _approval = await self._pause_on_send(
            llm, redis_client, model_id, chat_id
        )
        messages_repo = MessagesRepository()
        active_path = await messages_repo.get_active_path(chat_id)
        await messages_repo.create(
            chat_id,
            {"role": "user", "content": "Never mind, something else"},
            parent_id=active_path[-1].id,
        )

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        assert action_handler.executions == []
        runs = await runs_by_title(chat_id)
        assert runs["Send"].status == SubagentStatus.STOPPED
        [approval] = await run_approvals(runs["Send"])
        assert approval.status == ToolApprovalStatus.EXPIRED
        sent = json.dumps(llm.calls_for(MAIN)[-1]["messages"])
        assert "Acme renews in March." in sent
        assert INTERRUPTED_BY_USER_ERROR in sent

    async def test_new_message_after_web_placeholder_keeps_finished_reports(
        self, seeded_chat, redis_client, action_handler
    ):
        """The web app answers the paused wait call with a generic
        interrupted placeholder before saving the new message. The finished
        sub-agent's report must still reach the model, on this turn and the next."""
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, send_and_look_up([text("Sure."), text("Again.")]))
        await self._pause_on_send(llm, redis_client, model_id, chat_id)
        wait_id = await unanswered_wait_id(chat_id)
        messages_repo = MessagesRepository()
        active_path = await messages_repo.get_active_path(chat_id)
        placeholder = await messages_repo.create(
            chat_id,
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": wait_id,
                        "content": [
                            {
                                "type": "text",
                                "text": "Tool call wait did not complete because the previous response was interrupted. Treat this tool call as failed and retry it if the result is still needed.",
                            }
                        ],
                        "is_error": True,
                    }
                ],
            },
            parent_id=active_path[-1].id,
        )
        await messages_repo.create(
            chat_id,
            {"role": "user", "content": "Never mind, something else"},
            parent_id=placeholder.id,
        )

        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        runs = await runs_by_title(chat_id)
        assert runs["Send"].status == SubagentStatus.STOPPED
        sent = json.dumps(llm.calls_for(MAIN)[-1]["messages"])
        assert "Acme renews in March." in sent
        assert INTERRUPTED_BY_USER_ERROR in sent
        assert "did not complete because the previous response" not in sent

        active_path = await messages_repo.get_active_path(chat_id)
        await messages_repo.create(
            chat_id,
            {"role": "user", "content": "And one more"},
            parent_id=active_path[-1].id,
        )
        events = await run_chat(llm, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        sent = json.dumps(llm.calls_for(MAIN)[-1]["messages"])
        assert "Acme renews in March." in sent

    async def test_stop_ends_a_paused_subagent(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(model_id, send_and_look_up([text("never")]))
        llm.hold = {"Look it up": asyncio.Event()}
        app = _build_chat_app(llm, redis_client, model_id)
        approvals_repo = ToolApprovalsRepository()
        async with _client(app) as client:
            stream = asyncio.create_task(collect_sse_events(client, chat_id))
            for _ in range(100):
                if await approvals_repo.list_for_chat(
                    chat_id=chat_id, statuses={ToolApprovalStatus.PENDING}
                ):
                    break
                await asyncio.sleep(0.1)
            await redis_client.set(cancel_key(chat_id), "1", ex=30)
            events = await asyncio.wait_for(stream, timeout=10)

        assert events[-1][0] == "end_of_stream"
        assert events_of(events, "approval_required") == []
        assert action_handler.executions == []
        runs = await runs_by_title(chat_id)
        assert {run.status for run in runs.values()} == {SubagentStatus.STOPPED}
        [approval] = await run_approvals(runs["Send"])
        assert approval.status == ToolApprovalStatus.EXPIRED

    async def test_approval_after_a_restart_continues_from_stored_state(
        self, seeded_chat, redis_client, action_handler
    ):
        chat_id, user_id, model_id = seeded_chat
        before = ScriptedLLM(model_id, send_and_look_up([text("never")]))
        _events, _runs, approval = await self._pause_on_send(
            before, redis_client, model_id, chat_id
        )
        await ToolApprovalsRepository().update_status(
            approval.id, ToolApprovalStatus.APPROVED, user_id
        )

        # A new process: nothing from the first run is in memory.
        after = ScriptedLLM(
            model_id,
            {
                MAIN: [text("All done.")],
                "Send the email": [text("Sent it.")],
                "Look it up": [text("must not run again")],
            },
        )
        events = await run_chat(after, redis_client, model_id, chat_id)

        assert end_reason(events) == "completed"
        assert action_handler.executions == [{"to": "pat@example.com"}]
        assert after.calls_for("Look it up") == []
        result_body = result_text(await reports(chat_id))
        assert "Sent it." in result_body
        assert "Acme renews in March." in result_body


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestLimits:
    async def test_too_many_tasks_is_rejected(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.handler.SUBAGENT_MAX_TASKS", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "A", "instructions": "a"},
                        {"title": "B", "instructions": "b"},
                    ),
                    text("I'll do it myself."),
                ],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        result = await delegate_result(chat_id)
        assert result["is_error"] is True
        assert "at most 1 tasks" in result_text(result)
        assert await runs_by_title(chat_id) == {}

    async def test_delegate_calls_per_user_message(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.handler.SUBAGENT_MAX_DELEGATE_CALLS", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "First", "instructions": "first"}),
                    delegate(
                        {"title": "Second", "instructions": "second"},
                        tool_id="toolu_delegate_2",
                    ),
                    text("Done."),
                ],
                "first": [text("First report.")],
                "second": [text("never")],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        assert (await delegate_result(chat_id))["is_error"] is False
        second = await delegate_result(chat_id, "toolu_delegate_2")
        assert second["is_error"] is True
        assert "limit" in result_text(second)
        assert set(await runs_by_title(chat_id)) == {"First"}

        # A new user message resets the count.
        await MessagesRepository().create(chat_id, {"role": "user", "content": "Again"})
        llm.scripts[MAIN] = [
            delegate({"title": "Third", "instructions": "third"}, tool_id="toolu_3"),
            text("Done again."),
        ]
        llm.scripts["third"] = [text("Third report.")]
        llm.started["third"] = asyncio.Event()
        llm.calls.clear()
        await run_chat(llm, redis_client, model_id, chat_id)
        assert (await delegate_result(chat_id, "toolu_3"))["is_error"] is False

    async def test_step_limit_ends_as_partial(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.runner.SUBAGENT_MAX_ITERATIONS", 2)
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Long", "instructions": "Dig deep"}),
                    text("Done."),
                ],
                "Dig deep": [
                    search("one", "toolu_1"),
                    search("two", "toolu_2"),
                    text("never"),
                ],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        assert len(llm.calls_for("Dig deep")) == 2
        run = (await runs_by_title(chat_id))["Long"]
        assert run.status == SubagentStatus.PARTIAL
        assert "step limit" in (run.error or "")

    async def test_time_limit_ends_as_partial(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.runner.SUBAGENT_TIMEOUT_SECONDS", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Stuck", "instructions": "Hang"}),
                    text("Done."),
                ],
                "Hang": [text("never")],
            },
        )
        llm.hold = {"Hang": asyncio.Event()}

        await run_chat(llm, redis_client, model_id, chat_id)

        run = (await runs_by_title(chat_id))["Stuck"]
        assert run.status == SubagentStatus.PARTIAL
        assert "time limit" in (run.error or "")

    async def test_concurrency_limit(self, seeded_chat, redis_client, monkeypatch):
        monkeypatch.setattr("subagents.supervisor.SUBAGENT_MAX_CONCURRENT", 1)
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "A", "instructions": "a"},
                        {"title": "B", "instructions": "b"},
                        {"title": "C", "instructions": "c"},
                    ),
                    text("Done."),
                ],
                "a": [text("A.")],
                "b": [text("B.")],
                "c": [text("C.")],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        assert llm.max_in_flight == 1
        runs = await runs_by_title(chat_id)
        assert {run.status for run in runs.values()} == {SubagentStatus.COMPLETED}

    async def test_process_wide_concurrency_limit(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.supervisor._process_slots", asyncio.Semaphore(1))
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate(
                        {"title": "A", "instructions": "a"},
                        {"title": "B", "instructions": "b"},
                        {"title": "C", "instructions": "c"},
                    ),
                    text("Done."),
                ],
                "a": [text("A.")],
                "b": [text("B.")],
                "c": [text("C.")],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        assert llm.max_in_flight == 1
        runs = await runs_by_title(chat_id)
        assert {run.status for run in runs.values()} == {SubagentStatus.COMPLETED}

    async def test_long_reports_are_truncated(
        self, seeded_chat, redis_client, monkeypatch
    ):
        monkeypatch.setattr("subagents.runner.SUBAGENT_MAX_REPORT_WORDS", 3)
        chat_id, _user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    delegate({"title": "Wordy", "instructions": "Write a lot"}),
                    text("Done."),
                ],
                "Write a lot": [text("one two three four five six")],
            },
        )

        await run_chat(llm, redis_client, model_id, chat_id)

        run = (await runs_by_title(chat_id))["Wordy"]
        assert run.report == "one two three … [report truncated]"


class TestRunsRepository:
    async def test_runs_left_running_after_a_restart_read_as_failed(
        self, seeded_chat, db_pool
    ):
        chat_id, _user_id, _model_id = seeded_chat
        repo = SubagentRunsRepository()
        stale = await repo.create(
            chat_id=chat_id,
            tool_call_id="toolu_old",
            task_index=0,
            title="Old",
            instructions="old",
            model_id=None,
            model_name=None,
            allowed_tools=None,
        )
        live = await repo.create(
            chat_id=chat_id,
            tool_call_id="toolu_new",
            task_index=0,
            title="New",
            instructions="new",
            model_id=None,
            model_name=None,
            allowed_tools=None,
        )
        async with db_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runs SET started_at = $2 WHERE id = $1",
                stale.id,
                datetime.now(UTC) - timedelta(hours=1),
            )

        runs = {run.id: run for run in await repo.list_for_chat(chat_id)}

        assert runs[stale.id].status == SubagentStatus.FAILED
        assert runs[stale.id].error == INTERRUPTED_ERROR
        assert runs[live.id].status == SubagentStatus.RUNNING


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
class TestToolCallEvents:
    async def test_main_and_subagent_calls_each_reach_the_hook_once(
        self, seeded_chat, redis_client, db_pool
    ):
        chat_id, user_id, model_id = seeded_chat
        llm = ScriptedLLM(
            model_id,
            {
                MAIN: [
                    search("mine", "toolu_main"),
                    delegate({"title": "Acme", "instructions": "Research Acme"}),
                    text("Acme renews in March."),
                ],
                "Research Acme": [
                    search("acme", "toolu_a1"),
                    text("Acme renews in March [citation:1]."),
                ],
            },
        )
        recorder = Recorder()
        set_active_extensions([recorder])
        try:
            await run_chat(llm, redis_client, model_id, chat_id)
        finally:
            set_active_extensions([])

        run = (await runs_by_title(chat_id))["Acme"]
        by_call = {event.tool_call_id: event for event in recorder.events}
        assert len(by_call) == len(recorder.events)
        assert {"toolu_main", "toolu_a1", DELEGATE_ID} <= set(by_call)
        assert by_call["toolu_main"].agent_run_id is None
        assert by_call["toolu_a1"].agent_run_id == run.id
        for event in recorder.events:
            assert (event.chat_id, event.user_id) == (chat_id, user_id)


@pytest.mark.usefixtures("fresh_registries", "redis_keys")
async def test_auto_approve_covers_sub_agents(
    seeded_chat, redis_client, db_pool, action_handler, monkeypatch
):
    chat_id, _user_id, model_id = seeded_chat
    await db_pool.execute(
        "UPDATE chats SET approval_mode = 'auto' WHERE id = $1", chat_id
    )
    source = ToolCallSource(
        source_id="source-1",
        source_type="gmail",
        source_name="Gmail",
        action_name="send_email",
        description="Send an email",
        is_write=True,
        uses_shared_account=False,
    )
    monkeypatch.setattr(
        action_handler, "tool_call_source", lambda _name: source, raising=False
    )
    llm = ScriptedLLM(model_id, send_and_look_up([text("Sent.")]))
    prompts: list[str] = []

    async def generate_response(prompt, max_tokens=None, **_kwargs):
        prompts.append(prompt)
        reply = {
            "only_reads": False,
            "asked_for": True,
            "goes_further": False,
            "deletes_or_overwrites": False,
            "contacts_people": False,
            "changes_access": False,
            "sensitive": False,
            "many_things": False,
            "unclear": False,
            "reason": "Fine.",
        }
        return json.dumps(reply), TokenUsage(input_tokens=1, output_tokens=1)

    llm.generate_response = generate_response

    events = await run_chat(llm, redis_client, model_id, chat_id)

    assert end_reason(events) == "completed"
    assert action_handler.executions == [{"to": "pat@example.com"}]
    # The check judges against what the person typed, not the main agent's
    # instructions to the sub-agent.
    assert "Send the email" not in prompts[0]
    assert '"Hello"' in prompts[0]
    [approval] = await run_approvals((await runs_by_title(chat_id))["Send"])
    assert approval.approval_source is ApprovalSource.MODEL_CHECK
