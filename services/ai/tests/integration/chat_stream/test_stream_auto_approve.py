"""Calls that run without asking: auto-approve mode and always-allowed actions."""

from __future__ import annotations

import asyncio
import json

import pytest

from db import MessagesRepository
from db.tool_approvals import (
    ApprovalSource,
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from providers import ProviderError, TokenUsage
from streaming.run import cancel_key
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import (
    ScriptedActionHandler,
    _build_chat_app,
    _client,
    _install_scripted_registry,
)
from tools import ToolResult
from tools.registry import ToolCallSource

pytestmark = pytest.mark.integration

TOOL = "jira__edit_issue"
TOOL_INPUT = {"issue": "OMNI-1", "labels": ["bug"]}
SAFE = {
    "only_reads": False,
    "asked_for": True,
    "goes_further": False,
    "deletes_or_overwrites": False,
    "contacts_people": False,
    "changes_access": False,
    "sensitive": False,
    "many_things": False,
    "unclear": False,
    "reason": "Adds the label you asked for.",
}


class SourceActionHandler(ScriptedActionHandler):
    def __init__(self, *, uses_shared_account: bool = False) -> None:
        super().__init__(
            requires_approval=True,
            results=[ToolResult(content=[{"type": "text", "text": "edited"}])],
            tool_name=TOOL,
        )
        self.uses_shared_account = uses_shared_account

    def tool_call_source(self, _tool_name: str) -> ToolCallSource:
        return ToolCallSource(
            source_id="source-1",
            source_type="jira",
            source_name="Jira",
            action_name="edit_issue",
            description="Edit an issue",
            is_write=True,
            uses_shared_account=self.uses_shared_account,
        )


class CheckingLLM(GatedRecordingLLM):
    """Answers the approval check with ``replies``, in order."""

    def __init__(self, responses, model_id, replies, *, fail_on_call=None) -> None:
        super().__init__(responses, model_id, fail_on_call=fail_on_call)
        self.replies = list(replies)
        self.prompts: list[str] = []

    async def generate_response(self, prompt, max_tokens=None, **_kwargs):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = await reply()
        return json.dumps(reply), TokenUsage(input_tokens=10, output_tokens=5)


def one_call(model_id: str, replies, *, fail_on_call=None) -> CheckingLLM:
    return CheckingLLM(
        [
            ("tool_call", {"name": TOOL, "input": TOOL_INPUT, "id": "toolu_edit"}),
            ("text", "Done."),
        ],
        model_id,
        replies,
        fail_on_call=fail_on_call,
    )


async def set_mode(db_pool, chat_id: str, mode: str) -> None:
    await db_pool.execute(
        "UPDATE chats SET approval_mode = $2 WHERE id = $1", chat_id, mode
    )


async def always_allow(db_pool, user_id: str, *, source_id: str = "source-1") -> None:
    await db_pool.execute(
        "INSERT INTO configuration (scope, user_id, key, value) "
        "VALUES ('user', $1, 'always_allowed_actions', $2::jsonb)",
        user_id,
        json.dumps(
            {
                "actions": [
                    {
                        "source_id": source_id,
                        "source_type": "jira",
                        "action_name": "edit_issue",
                        "example": {"issue": "OMNI-9", "labels": ["docs"]},
                    }
                ]
            }
        ),
    )


@pytest.fixture
async def admin_switch_off(db_pool):
    await db_pool.execute(
        "INSERT INTO configuration (scope, user_id, key, value) "
        "VALUES ('global', NULL, 'skip_approvals_enabled', '{\"enabled\": false}')"
    )
    yield
    await db_pool.execute(
        "DELETE FROM configuration WHERE key = 'skip_approvals_enabled'"
    )


async def run(llm, redis_client, model_id: str, chat_id: str):
    app = _build_chat_app(llm, redis_client, model_id)
    async with _client(app) as client:
        return await asyncio.wait_for(collect_sse_events(client, chat_id), timeout=30)


def of_type(events, event_type: str) -> list[dict]:
    return [json.loads(data) for kind, data, _ in events if kind == event_type]


async def approvals(chat_id: str):
    return await ToolApprovalsRepository().list_for_chat(
        chat_id=chat_id,
        approval_type=ToolApprovalType.APPROVAL,
        statuses=set(ToolApprovalStatus),
    )


@pytest.mark.usefixtures("redis_keys")
class TestAutoApprove:
    async def test_small_change_runs_and_is_recorded(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [SAFE])

        events = await run(llm, redis_client, model_id, chat_id)

        assert handler.executions == [TOOL_INPUT]
        assert of_type(events, "approval_required") == []
        assert of_type(events, "tool_approved") == [
            {
                "tool_call_id": "toolu_edit",
                "approval_source": "model_check",
                "review_reason": "Adds the label you asked for.",
                "agent_run_id": None,
            }
        ]
        [row] = await approvals(chat_id)
        assert row.status == ToolApprovalStatus.COMPLETED
        assert row.approval_source is ApprovalSource.MODEL_CHECK
        assert row.resolved_by is None
        assert row.user_id == user_id
        assert (row.source_id, row.action_name) == ("source-1", "edit_issue")
        assert '"Hello"' in llm.prompts[0]

    async def test_risky_change_asks_with_the_reason(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [{**SAFE, "contacts_people": True}])

        events = await run(llm, redis_client, model_id, chat_id)

        assert handler.executions == []
        [event] = of_type(events, "approval_required")
        assert event["review_reason"] == "it sends something to other people"
        assert event["can_always_allow"] is True
        [row] = await approvals(chat_id)
        assert row.status == ToolApprovalStatus.PENDING
        assert row.approval_source is None

    @pytest.mark.parametrize(
        "reply", [ProviderError("down", provider_type="test"), {"asked_for": True}]
    )
    async def test_failed_check_asks(
        self, reply, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)

        events = await run(one_call(model_id, [reply]), redis_client, model_id, chat_id)

        assert handler.executions == []
        [event] = of_type(events, "approval_required")
        assert event["review_reason"] == "the automatic check didn't work this time"

    async def test_ask_first_never_calls_the_check(
        self, seeded_chat, redis_client, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [])

        events = await run(llm, redis_client, model_id, chat_id)

        assert llm.prompts == []
        assert handler.executions == []
        [event] = of_type(events, "approval_required")
        assert event["review_reason"] is None

    async def test_shared_account_always_asks(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        await always_allow(db_pool, user_id)
        handler = SourceActionHandler(uses_shared_account=True)
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [])

        events = await run(llm, redis_client, model_id, chat_id)

        assert llm.prompts == []
        assert handler.executions == []
        [event] = of_type(events, "approval_required")
        assert event["can_always_allow"] is False

    async def test_admin_switch_turns_everything_off(
        self, seeded_chat, redis_client, db_pool, monkeypatch, admin_switch_off
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        await always_allow(db_pool, user_id)
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [])

        await run(llm, redis_client, model_id, chat_id)

        assert llm.prompts == []
        assert handler.executions == []

    async def test_stop_during_the_check_runs_nothing(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)

        async def stop_then_approve():
            await redis_client.set(cancel_key(chat_id), "1")
            return SAFE

        await run(
            one_call(model_id, [stop_then_approve]), redis_client, model_id, chat_id
        )

        assert handler.executions == []
        assert await approvals(chat_id) == []

    async def test_passing_calls_run_while_the_rest_ask(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = CheckingLLM(
            [
                (
                    "tool_calls",
                    [
                        {"name": TOOL, "input": {"issue": "A"}, "id": "toolu_a"},
                        {"name": TOOL, "input": {"issue": "B"}, "id": "toolu_b"},
                    ],
                ),
                ("text", "Done."),
            ],
            model_id,
            [SAFE, {**SAFE, "deletes_or_overwrites": True}],
        )

        events = await run(llm, redis_client, model_id, chat_id)

        assert handler.executions == [{"issue": "A"}]
        [event] = of_type(events, "approval_required")
        assert [item["tool_call_id"] for item in event["approvals"]] == ["toolu_b"]

        await ToolApprovalsRepository().update_status(
            event["approval_id"], ToolApprovalStatus.APPROVED, user_id
        )
        await run(llm, redis_client, model_id, chat_id)
        assert handler.executions == [{"issue": "A"}, {"issue": "B"}]


@pytest.mark.usefixtures("redis_keys")
class TestAlwaysAllow:
    async def test_same_kind_runs_in_ask_first_mode(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await always_allow(db_pool, user_id)
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        answers = {**SAFE, "contacts_people": True, "deletes_or_overwrites": True}
        llm = one_call(model_id, [{"same_kind": True}, answers])

        events = await run(llm, redis_client, model_id, chat_id)

        assert handler.executions == [TOOL_INPUT]
        assert of_type(events, "tool_approved")[0]["approval_source"] == (
            "always_allowed"
        )
        assert "OMNI-9" in llm.prompts[0]
        assert '"Hello"' in llm.prompts[1]

    @pytest.mark.parametrize("mode", ["ask", "auto"])
    @pytest.mark.parametrize("answer", [{"asked_for": False}, {"goes_further": True}])
    async def test_same_kind_asks_when_the_person_did_not_ask_for_it(
        self, mode, answer, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, mode)
        await always_allow(db_pool, user_id)
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [{"same_kind": True}, {**SAFE, **answer}])

        events = await run(llm, redis_client, model_id, chat_id)

        assert handler.executions == []
        [event] = of_type(events, "approval_required")
        assert event["review_reason"] == "you didn't clearly ask for this"

    async def test_other_kind_asks(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await always_allow(db_pool, user_id)
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)

        events = await run(
            one_call(model_id, [{"same_kind": False}]), redis_client, model_id, chat_id
        )

        assert handler.executions == []
        assert len(of_type(events, "approval_required")) == 1

    async def test_other_kind_still_gets_the_risk_check_in_auto_mode(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        await always_allow(db_pool, user_id)
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)

        events = await run(
            one_call(model_id, [{"same_kind": False}, SAFE]),
            redis_client,
            model_id,
            chat_id,
        )

        assert handler.executions == [TOOL_INPUT]
        assert of_type(events, "tool_approved")[0]["approval_source"] == "model_check"

    async def test_another_source_does_not_match(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await always_allow(db_pool, user_id, source_id="source-2")
        handler = SourceActionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = one_call(model_id, [])

        await run(llm, redis_client, model_id, chat_id)

        assert llm.prompts == []
        assert handler.executions == []


@pytest.mark.usefixtures("redis_keys")
async def test_tool_results_never_reach_the_check(
    seeded_chat, redis_client, db_pool, monkeypatch
):
    chat_id, _user_id, model_id = seeded_chat
    await set_mode(db_pool, chat_id, "auto")
    path = await MessagesRepository().get_active_path(chat_id)
    assistant = await MessagesRepository().create(
        chat_id,
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "ASSISTANT-WORDS"},
                {"type": "tool_use", "id": "toolu_read", "name": "read", "input": {}},
            ],
        },
        parent_id=path[-1].id,
    )
    result = await MessagesRepository().create(
        chat_id,
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_read",
                    "content": [{"type": "text", "text": "DOCUMENT-WORDS"}],
                }
            ],
        },
        parent_id=assistant.id,
    )
    await MessagesRepository().create(
        chat_id,
        {"role": "user", "content": "Label OMNI-1 as a bug"},
        parent_id=result.id,
    )
    handler = SourceActionHandler()
    _install_scripted_registry(monkeypatch, handler)
    llm = one_call(model_id, [SAFE])

    await run(llm, redis_client, model_id, chat_id)

    assert "Label OMNI-1 as a bug" in llm.prompts[0]
    assert "ASSISTANT-WORDS" not in llm.prompts[0]
    assert "DOCUMENT-WORDS" not in llm.prompts[0]
