"""Approval and OAuth intervention resume."""

from __future__ import annotations

import asyncio
import json
import time
import pytest
from db.connection import get_db_pool
from ulid import ULID
from db import MessagesRepository
from db.tool_approvals import (
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from streaming.run import enqueue_steering_message, run_lock_key
from tests.helpers import GatedRecordingLLM, collect_sse_events, user_text
from tools import ToolResult
from tools.ask_user_handler import TOOL_NAME as ASK_USER_TOOL_NAME, AskUserHandler
from tools.omni_tool_result import OAuthRequiredPayload
from tests.integration.chat_stream.support import (
    MultiActionHandler,
    ScriptedActionHandler,
    _build_chat_app,
    _client,
    _install_scripted_registry,
    _interventions,
)


pytestmark = pytest.mark.integration


class TestInterventionResume:
    @pytest.mark.asyncio
    async def test_pending_intervention_recovery_drains_fifo_without_resuming_superseded_call(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        messages_repo = MessagesRepository()
        active_path = await messages_repo.get_active_path(chat_id)
        tool_call_id = "toolu_pending_recovery"
        await messages_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tool_call_id,
                        "name": "test__pending_recovery",
                        "input": {},
                    }
                ],
            },
            parent_id=active_path[-1].id,
        )
        await ToolApprovalsRepository().create_pending(
            chat_id=chat_id,
            user_id=user_id,
            tool_name="test__pending_recovery",
            tool_input={},
            tool_call_id=tool_call_id,
        )
        handler = ScriptedActionHandler(
            requires_approval=True,
            results=[ToolResult(content=[{"type": "text", "text": "must not run"}])],
            tool_name="test__pending_recovery",
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM([("text", "Recovered safely.")], model_id)

        await redis_client.set(run_lock_key(chat_id), "open")
        first_id, second_id = str(ULID()), str(ULID())
        for message_id, content in (
            (first_id, "first queued instruction"),
            (second_id, "second queued instruction"),
        ):
            assert (
                await enqueue_steering_message(
                    redis_client,
                    chat_id,
                    message_id,
                    {"role": "user", "content": content},
                )
                == "accepted"
            )
        await redis_client.delete(run_lock_key(chat_id))

        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert handler.executions == []
        assert any(event_type == "end_of_stream" for event_type, _, _ in events)
        assert len(llm.calls) == 1
        provider_messages = llm.calls[0]["messages"]
        assert [user_text(message) for message in provider_messages[-2:]] == [
            "first queued instruction",
            "second queued instruction",
        ]

    @pytest.mark.asyncio
    async def test_same_run_oauth_preflight_skips_execution_when_steered(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        oauth_payload = OAuthRequiredPayload(
            source_id="source-1",
            source_type="google_drive",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )

        class OAuthHandler:
            executions: list[dict] = []
            tool_name = "google_drive__create"

            def get_tools(self):
                return [
                    {
                        "name": self.tool_name,
                        "description": "OAuth test tool",
                        "input_schema": {"type": "object", "properties": {}},
                    }
                ]

            def can_handle(self, tool_name: str) -> bool:
                return tool_name == self.tool_name

            def requires_approval(self, _tool_name: str) -> bool:
                return False

            async def check_oauth_required(
                self, _tool_name: str, _tool_input: dict, _context
            ):
                return oauth_payload

            async def execute(self, _tool_name: str, tool_input: dict, _context):
                self.executions.append(tool_input)
                return ToolResult(content=[{"type": "text", "text": "must not run"}])

        handler = OAuthHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": handler.tool_name,
                        "input": {"title": "blocked"},
                        "id": "toolu_same_run_oauth",
                    },
                ),
                ("text", "Steering handled instead."),
            ],
            model_id,
        )
        llm.hold(0, at="pre")
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            stream_task = asyncio.create_task(collect_sse_events(client, chat_id))
            deadline = time.monotonic() + 5
            while len(llm.calls) < 1 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            steering_id = str(ULID())
            response = await client.post(
                f"/chat/{chat_id}/steering",
                json={
                    "message_id": steering_id,
                    "message": {"role": "user", "content": "do this instead"},
                },
            )
            assert response.status_code == 202
            llm.release(0)
            events = await stream_task

        assert handler.executions == []
        assert len(llm.calls) == 2
        assert any(event_type == "end_of_stream" for event_type, _, _ in events)

    @pytest.mark.asyncio
    async def test_approved_action_executes_once_and_completes_intervention(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        handler = ScriptedActionHandler(
            requires_approval=True,
            results=[
                ToolResult(
                    content=[{"type": "text", "text": "Email sent"}],
                    is_error=False,
                )
            ],
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": handler.tool_name,
                        "input": {"to": "person@example.com"},
                        "id": "toolu_approval",
                    },
                ),
                ("text", "The email was sent."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            assert any(
                event_type == "approval_required" for event_type, _, _ in paused_events
            )
            assert handler.executions == []

            approvals = await _interventions(
                chat_id,
                ToolApprovalType.APPROVAL,
                {ToolApprovalStatus.PENDING},
            )
            assert len(approvals) == 1
            await ToolApprovalsRepository().update_status(
                approvals[0].id, ToolApprovalStatus.APPROVED, user_id
            )

            resumed_events = await collect_sse_events(client, chat_id)

        assert handler.executions == [{"to": "person@example.com"}]
        assert any(event_type == "end_of_stream" for event_type, _, _ in resumed_events)
        completed = await _interventions(
            chat_id,
            ToolApprovalType.APPROVAL,
            {ToolApprovalStatus.COMPLETED},
        )
        assert [approval.id for approval in completed] == [approvals[0].id]

        active_path = await MessagesRepository().get_active_path(chat_id)
        tool_result_messages = [
            message
            for message in active_path
            if message.message["role"] == "user"
            and isinstance(message.message.get("content"), list)
            and any(
                block.get("type") == "tool_result"
                for block in message.message["content"]
            )
        ]
        assert len(tool_result_messages) == 1
        assert len(llm.calls) == 2
        assert llm.calls[1]["messages"][-1] == tool_result_messages[0].message

    @pytest.mark.asyncio
    async def test_user_question_waits_then_returns_the_answer(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        _install_scripted_registry(monkeypatch, AskUserHandler())
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": ASK_USER_TOOL_NAME,
                        "input": {
                            "question": "Which format?",
                            "options": [{"label": "Onsite"}, {"label": "Remote"}],
                        },
                        "id": "toolu_question",
                    },
                ),
                ("text", "Remote it is."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            assert any(
                event_type == "approval_required" for event_type, _, _ in paused_events
            )
            assert len(llm.calls) == 1

            approvals = await _interventions(
                chat_id, ToolApprovalType.APPROVAL, {ToolApprovalStatus.PENDING}
            )
            assert [approval.tool_name for approval in approvals] == [
                ASK_USER_TOOL_NAME
            ]
            pool = await get_db_pool()
            await pool.execute(
                "UPDATE tool_approvals SET status = 'approved', answer = $2::jsonb WHERE id = $1",
                approvals[0].id,
                json.dumps({"selected": ["Remote"], "text": "with a day trip"}),
            )

            await collect_sse_events(client, chat_id)

        assert len(llm.calls) == 2
        result = llm.calls[1]["messages"][-1]["content"][0]
        assert result["tool_use_id"] == "toolu_question"
        assert not result.get("is_error")
        assert json.loads(result["content"][0]["text"]) == {
            "selected": ["Remote"],
            "text": "with a day trip",
        }

    @pytest.mark.asyncio
    async def test_invalid_user_question_is_rejected_without_asking(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        _install_scripted_registry(monkeypatch, AskUserHandler())
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": ASK_USER_TOOL_NAME,
                        "input": {"question": "Which?", "options": []},
                        "id": "toolu_bad_question",
                    },
                ),
                ("text", "Never mind."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert not any(event_type == "approval_required" for event_type, _, _ in events)
        result = llm.calls[1]["messages"][-1]["content"][0]
        assert result["is_error"] is True
        assert "options" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_denied_action_is_persisted_without_execution(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        handler = ScriptedActionHandler(
            requires_approval=True,
            results=[ToolResult(content=[{"type": "text", "text": "unexpected"}])],
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": handler.tool_name,
                        "input": {"to": "person@example.com"},
                        "id": "toolu_denied",
                    },
                ),
                ("text", "The email was not sent."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)
            approvals = await _interventions(
                chat_id,
                ToolApprovalType.APPROVAL,
                {ToolApprovalStatus.PENDING},
            )
            await ToolApprovalsRepository().update_status(
                approvals[0].id, ToolApprovalStatus.DENIED, user_id
            )
            await collect_sse_events(client, chat_id)

        assert handler.executions == []
        completed = await _interventions(
            chat_id,
            ToolApprovalType.APPROVAL,
            {ToolApprovalStatus.COMPLETED},
        )
        assert [approval.id for approval in completed] == [approvals[0].id]
        last_model_message = llm.calls[1]["messages"][-1]
        denial = last_model_message["content"][0]
        assert denial["type"] == "tool_result"
        assert denial["tool_use_id"] == "toolu_denied"
        assert denial["is_error"] is True
        assert "denied" in denial["content"][0]["text"].lower()

    @pytest.mark.asyncio
    async def test_approved_oauth_executes_once_then_completes_intervention(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        oauth_payload = OAuthRequiredPayload(
            source_id="source-1",
            source_type="gmail",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )
        handler = ScriptedActionHandler(
            requires_approval=False,
            results=[
                ToolResult(content=[], oauth_required=oauth_payload),
                ToolResult(content=[{"type": "text", "text": "Email sent"}]),
            ],
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": handler.tool_name,
                        "input": {"to": "person@example.com"},
                        "id": "toolu_oauth",
                    },
                ),
                ("text", "The email was sent."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            oauth_events = [
                json.loads(data)
                for event_type, data, _ in paused_events
                if event_type == "oauth_required"
            ]
            oauth_rows = await _interventions(
                chat_id,
                ToolApprovalType.OAUTH,
                {ToolApprovalStatus.PENDING},
            )
            assert len(oauth_rows) == 1
            assert oauth_events[0]["approval_id"] == oauth_rows[0].id
            await ToolApprovalsRepository().update_status(
                oauth_rows[0].id, ToolApprovalStatus.APPROVED, user_id
            )

            await collect_sse_events(client, chat_id)

        assert handler.executions == [
            {"to": "person@example.com"},
            {"to": "person@example.com"},
        ]
        completed = await _interventions(
            chat_id,
            ToolApprovalType.OAUTH,
            {ToolApprovalStatus.COMPLETED},
        )
        assert [approval.id for approval in completed] == [oauth_rows[0].id]
        assert len(llm.calls) == 2

    @pytest.mark.asyncio
    async def test_approved_oauth_unblocks_pending_sibling_for_same_source(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        oauth_payload = OAuthRequiredPayload(
            source_id="source-1",
            source_type="google_drive",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )

        class MultiOAuthHandler:
            def __init__(self) -> None:
                self.tool_names = {"google_drive__create", "google_drive__batch_update"}
                self.executions: list[str] = []

            def get_tools(self):
                return [
                    {
                        "name": tool_name,
                        "description": "Test OAuth connector action",
                        "input_schema": {"type": "object", "properties": {}},
                    }
                    for tool_name in sorted(self.tool_names)
                ]

            def can_handle(self, tool_name: str) -> bool:
                return tool_name in self.tool_names

            def requires_approval(self, tool_name: str) -> bool:
                return False

            async def execute(
                self, tool_name: str, _tool_input: dict, _context
            ) -> ToolResult:
                self.executions.append(tool_name)
                if len(self.executions) <= 2:
                    return ToolResult(content=[], oauth_required=oauth_payload)
                return ToolResult(
                    content=[{"type": "text", "text": f"{tool_name} completed"}]
                )

        handler = MultiOAuthHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_calls",
                    [
                        {
                            "name": "google_drive__create",
                            "input": {"title": "Pie chart"},
                            "id": "toolu_create",
                        },
                        {
                            "name": "google_drive__batch_update",
                            "input": {"spreadsheet_id": "sheet-1"},
                            "id": "toolu_batch_update",
                        },
                    ],
                ),
                ("text", "The spreadsheet is ready."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            oauth_events = [
                json.loads(data)
                for event_type, data, _ in paused_events
                if event_type == "oauth_required"
            ]
            assert len(oauth_events) == 2
            oauth_rows = await _interventions(
                chat_id,
                ToolApprovalType.OAUTH,
                {ToolApprovalStatus.PENDING},
            )
            assert [row.tool_call_id for row in oauth_rows] == [
                "toolu_create",
                "toolu_batch_update",
            ]

            await ToolApprovalsRepository().update_status(
                oauth_rows[0].id, ToolApprovalStatus.APPROVED, user_id
            )
            resumed_events = await collect_sse_events(client, chat_id)

        assert not any(
            event_type == "oauth_required" for event_type, _, _ in resumed_events
        )
        assert handler.executions == [
            "google_drive__create",
            "google_drive__batch_update",
            "google_drive__create",
            "google_drive__batch_update",
        ]
        completed = await _interventions(
            chat_id,
            ToolApprovalType.OAUTH,
            {ToolApprovalStatus.COMPLETED},
        )
        assert [row.id for row in completed] == [row.id for row in oauth_rows]
        assert len(llm.calls) == 2

    @pytest.mark.asyncio
    async def test_oauth_preflight_runs_before_approval_for_same_tool(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        oauth_payload = OAuthRequiredPayload(
            source_id="source-1",
            source_type="google_drive",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )

        class OAuthBeforeApprovalHandler:
            def __init__(self) -> None:
                self.tool_name = "google_drive__google_workspace_call"
                self.oauth_connected = False
                self.executions: list[dict] = []

            def get_tools(self):
                return [
                    {
                        "name": self.tool_name,
                        "description": "Test connector action",
                        "input_schema": {"type": "object", "properties": {}},
                    }
                ]

            def can_handle(self, tool_name: str) -> bool:
                return tool_name == self.tool_name

            def requires_approval(self, tool_name: str) -> bool:
                return self.can_handle(tool_name)

            async def check_oauth_required(
                self, tool_name: str, _tool_input: dict, _context
            ) -> OAuthRequiredPayload | None:
                if self.can_handle(tool_name) and not self.oauth_connected:
                    return oauth_payload
                return None

            async def execute(
                self, _tool_name: str, tool_input: dict, _context
            ) -> ToolResult:
                self.executions.append(tool_input)
                return ToolResult(content=[{"type": "text", "text": "created"}])

        handler = OAuthBeforeApprovalHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": handler.tool_name,
                        "input": {"title": "Pie chart"},
                        "id": "toolu_create",
                    },
                ),
                ("text", "Done."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            event_types = [event_type for event_type, _, _ in paused_events]
            assert "oauth_required" in event_types
            assert "approval_required" not in event_types
            assert handler.executions == []

            approval_rows = await _interventions(
                chat_id,
                ToolApprovalType.APPROVAL,
                {ToolApprovalStatus.PENDING},
            )
            assert approval_rows == []

            oauth_rows = await _interventions(
                chat_id,
                ToolApprovalType.OAUTH,
                {ToolApprovalStatus.PENDING},
            )
            assert [row.tool_call_id for row in oauth_rows] == ["toolu_create"]
            await ToolApprovalsRepository().update_status(
                oauth_rows[0].id, ToolApprovalStatus.APPROVED, user_id
            )
            handler.oauth_connected = True

            resumed_events = await collect_sse_events(client, chat_id)

        resumed_event_types = [event_type for event_type, _, _ in resumed_events]
        assert "approval_required" in resumed_event_types
        assert "oauth_required" not in resumed_event_types
        assert handler.executions == []

    @pytest.mark.asyncio
    async def test_oauth_required_defers_approval_prompt_in_same_batch(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        oauth_payload = OAuthRequiredPayload(
            source_id="source-1",
            source_type="google_drive",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )

        class MixedInterventionHandler:
            def __init__(self) -> None:
                self.tool_names = {"google_drive__create", "google_drive__share"}
                self.executions: list[str] = []

            def get_tools(self):
                return [
                    {
                        "name": tool_name,
                        "description": "Test connector action",
                        "input_schema": {"type": "object", "properties": {}},
                    }
                    for tool_name in sorted(self.tool_names)
                ]

            def can_handle(self, tool_name: str) -> bool:
                return tool_name in self.tool_names

            def requires_approval(self, tool_name: str) -> bool:
                return tool_name == "google_drive__share"

            async def execute(
                self, tool_name: str, _tool_input: dict, _context
            ) -> ToolResult:
                self.executions.append(tool_name)
                if tool_name == "google_drive__create":
                    return ToolResult(content=[], oauth_required=oauth_payload)
                return ToolResult(content=[{"type": "text", "text": "shared"}])

        handler = MixedInterventionHandler()
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_calls",
                    [
                        {
                            "name": "google_drive__create",
                            "input": {"title": "Pie chart"},
                            "id": "toolu_create",
                        },
                        {
                            "name": "google_drive__share",
                            "input": {"spreadsheet_id": "sheet-1"},
                            "id": "toolu_share",
                        },
                    ],
                ),
                ("text", "Done."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            event_types = [event_type for event_type, _, _ in paused_events]
            assert "oauth_required" in event_types
            assert "approval_required" not in event_types

            oauth_rows = await _interventions(
                chat_id,
                ToolApprovalType.OAUTH,
                {ToolApprovalStatus.PENDING},
            )
            approval_rows = await _interventions(
                chat_id,
                ToolApprovalType.APPROVAL,
                {ToolApprovalStatus.PENDING},
            )
            assert [row.tool_call_id for row in oauth_rows] == ["toolu_create"]
            assert [row.tool_call_id for row in approval_rows] == ["toolu_share"]

            await ToolApprovalsRepository().update_status(
                oauth_rows[0].id, ToolApprovalStatus.APPROVED, user_id
            )
            resumed_events = await collect_sse_events(client, chat_id)

        resumed_event_types = [event_type for event_type, _, _ in resumed_events]
        assert "approval_required" in resumed_event_types
        assert "oauth_required" not in resumed_event_types
        assert handler.executions == ["google_drive__create"]

    @pytest.mark.asyncio
    async def test_oauth_still_required_reuses_the_existing_row(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        oauth_payload = OAuthRequiredPayload(
            source_id="source-1",
            source_type="gmail",
            provider="google",
            oauth_start_url="/api/oauth/start?source_id=source-1",
        )
        handler = ScriptedActionHandler(
            requires_approval=False,
            results=[ToolResult(content=[], oauth_required=oauth_payload)],
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": handler.tool_name,
                        "input": {"to": "person@example.com"},
                        "id": "toolu_oauth_repeat",
                    },
                )
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)
            oauth_rows = await _interventions(
                chat_id,
                ToolApprovalType.OAUTH,
                {ToolApprovalStatus.PENDING},
            )
            await ToolApprovalsRepository().update_status(
                oauth_rows[0].id, ToolApprovalStatus.APPROVED, user_id
            )
            resumed_events = await collect_sse_events(client, chat_id)

        oauth_events = [
            json.loads(data)
            for event_type, data, _ in resumed_events
            if event_type == "oauth_required"
        ]
        assert oauth_events[0]["approval_id"] == oauth_rows[0].id
        all_oauth_rows = await _interventions(
            chat_id,
            ToolApprovalType.OAUTH,
            {ToolApprovalStatus.PENDING, ToolApprovalStatus.APPROVED},
        )
        assert [approval.id for approval in all_oauth_rows] == [oauth_rows[0].id]
        assert len(handler.executions) == 2
        assert len(llm.calls) == 1

    @pytest.mark.asyncio
    async def test_multi_tool_batch_persists_unblocked_results_then_resumes_only_blocker(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        tool_names = {"test__a", "test__b", "test__c"}
        handler = MultiActionHandler(tool_names, {"test__b"})
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_calls",
                    [
                        {"name": "test__a", "input": {"value": "a"}, "id": "toolu_a"},
                        {"name": "test__b", "input": {"value": "b"}, "id": "toolu_b"},
                        {"name": "test__c", "input": {"value": "c"}, "id": "toolu_c"},
                    ],
                ),
                ("text", "All requested actions are complete."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            paused_events = await collect_sse_events(client, chat_id)
            assert any(
                event_type == "approval_required" for event_type, _, _ in paused_events
            )
            assert handler.executions == ["test__a", "test__c"]

            active_path = await MessagesRepository().get_active_path(chat_id)
            partial_results = [
                block
                for message in active_path
                if message.message["role"] == "user"
                and isinstance(message.message.get("content"), list)
                for block in message.message["content"]
                if block.get("type") == "tool_result"
            ]
            assert {result["tool_use_id"] for result in partial_results} == {
                "toolu_a",
                "toolu_c",
            }

            approvals = await _interventions(
                chat_id,
                ToolApprovalType.APPROVAL,
                {ToolApprovalStatus.PENDING},
            )
            assert [approval.tool_call_id for approval in approvals] == ["toolu_b"]
            await ToolApprovalsRepository().update_status(
                approvals[0].id, ToolApprovalStatus.APPROVED, user_id
            )
            await collect_sse_events(client, chat_id)

        assert handler.executions == ["test__a", "test__c", "test__b"]
        assert len(llm.calls) == 2
        logical_result_turn = llm.calls[1]["messages"][-1]
        assert logical_result_turn["role"] == "user"
        assert {
            block["tool_use_id"]
            for block in logical_result_turn["content"]
            if block.get("type") == "tool_result"
        } == {"toolu_a", "toolu_b", "toolu_c"}

    @pytest.mark.asyncio
    async def test_resume_repairs_unrelated_abandoned_call_instead_of_executing_it(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        messages_repo = MessagesRepository()
        active_path = await messages_repo.get_active_path(chat_id)
        abandoned = await messages_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_abandoned",
                        "name": "test__abandoned",
                        "input": {},
                    }
                ],
            },
            parent_id=active_path[-1].id,
        )
        await messages_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_intervention",
                        "name": "test__intervention",
                        "input": {},
                    }
                ],
            },
            parent_id=abandoned.id,
        )
        approval = await ToolApprovalsRepository().create_pending(
            chat_id=chat_id,
            user_id=user_id,
            tool_name="test__intervention",
            tool_input={},
            tool_call_id="toolu_intervention",
        )
        await ToolApprovalsRepository().update_status(
            approval.id, ToolApprovalStatus.APPROVED, user_id
        )

        handler = MultiActionHandler(
            {"test__abandoned", "test__intervention"}, {"test__intervention"}
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM([("text", "Intervention completed.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)

        assert handler.executions == ["test__intervention"]
        model_blocks = [
            block
            for message in llm.calls[0]["messages"]
            if message["role"] == "user" and isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") == "tool_result"
        ]
        abandoned_result = next(
            block for block in model_blocks if block["tool_use_id"] == "toolu_abandoned"
        )
        assert abandoned_result["is_error"] is True
        assert "interrupted" in abandoned_result["content"][0]["text"].lower()

    @pytest.mark.asyncio
    async def test_stale_intervention_is_expired_and_never_resumed(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        """When a newer user message arrives after an approved intervention
        batch, the batch is treated as interrupted: the tool is not executed and
        the stale intervention is retired so later reconnects stop bypassing the
        no-new-message guard."""
        chat_id, user_id, model_id = seeded_chat
        messages_repo = MessagesRepository()
        active_path = await messages_repo.get_active_path(chat_id)
        intervention = await messages_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_stale",
                        "name": "test__stale",
                        "input": {},
                    }
                ],
            },
            parent_id=active_path[-1].id,
        )
        await messages_repo.create(
            chat_id,
            {
                "role": "user",
                "content": "Newer question that supersedes the pending call.",
            },
            parent_id=intervention.id,
        )
        approval = await ToolApprovalsRepository().create_pending(
            chat_id=chat_id,
            user_id=user_id,
            tool_name="test__stale",
            tool_input={},
            tool_call_id="toolu_stale",
        )
        await ToolApprovalsRepository().update_status(
            approval.id, ToolApprovalStatus.APPROVED, user_id
        )

        handler = MultiActionHandler({"test__stale"}, {"test__stale"})
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM([("text", "Got it, switching tasks.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        # The stale call must be repaired, never executed or resumed.
        assert handler.executions == []
        assert len(llm.calls) == 1
        request = llm.calls[0]["messages"]
        model_blocks = [
            block
            for message in request
            if message["role"] == "user" and isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") == "tool_result"
        ]
        stale_result = next(
            block for block in model_blocks if block["tool_use_id"] == "toolu_stale"
        )
        assert stale_result["is_error"] is True
        assert "interrupted" in stale_result["content"][0]["text"].lower()
        assert any(event_type == "end_of_stream" for event_type, _, _ in events)

        # The stale intervention is retired, so it no longer counts as pending.
        approvals = await _interventions(
            chat_id,
            ToolApprovalType.APPROVAL,
            {ToolApprovalStatus.EXPIRED},
        )
        assert [approval.tool_call_id for approval in approvals] == ["toolu_stale"]

        # A later reconnect without new input short-circuits instead of
        # generating again.
        async with _client(app) as client:
            await collect_sse_events(client, chat_id)
        assert len(llm.calls) == 1

    @pytest.mark.asyncio
    async def test_older_stale_intervention_expired_while_newer_batch_resumes(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        """When the active branch has both an older stale intervention batch and
        a newer terminal resumable batch, only the newest batch's intervention
        survives: the stale one is expired on the first handler run instead of
        lingering in stream status until a later reconnect."""
        chat_id, user_id, model_id = seeded_chat
        messages_repo = MessagesRepository()
        active_path = await messages_repo.get_active_path(chat_id)
        stale_msg = await messages_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_older_stale",
                        "name": "test__older_stale",
                        "input": {},
                    }
                ],
            },
            parent_id=active_path[-1].id,
        )
        await messages_repo.create(
            chat_id,
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_newer_resume",
                        "name": "test__newer_resume",
                        "input": {},
                    }
                ],
            },
            parent_id=stale_msg.id,
        )
        stale_approval = await ToolApprovalsRepository().create_pending(
            chat_id=chat_id,
            user_id=user_id,
            tool_name="test__older_stale",
            tool_input={},
            tool_call_id="toolu_older_stale",
        )
        resume_approval = await ToolApprovalsRepository().create_pending(
            chat_id=chat_id,
            user_id=user_id,
            tool_name="test__newer_resume",
            tool_input={},
            tool_call_id="toolu_newer_resume",
        )
        for approval in (stale_approval, resume_approval):
            await ToolApprovalsRepository().update_status(
                approval.id, ToolApprovalStatus.APPROVED, user_id
            )

        handler = MultiActionHandler(
            {"test__older_stale", "test__newer_resume"},
            {"test__older_stale", "test__newer_resume"},
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM([("text", "Done.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)

        # Only the terminal batch executes.
        assert handler.executions == ["test__newer_resume"]

        # The stale intervention is retired on this run; the resumable one
        # completed normally.
        stale = await _interventions(
            chat_id, ToolApprovalType.APPROVAL, {ToolApprovalStatus.EXPIRED}
        )
        assert [approval.tool_call_id for approval in stale] == ["toolu_older_stale"]
        completed = await _interventions(
            chat_id, ToolApprovalType.APPROVAL, {ToolApprovalStatus.COMPLETED}
        )
        assert [approval.tool_call_id for approval in completed] == [
            "toolu_newer_resume"
        ]

        # The stale call is repaired for the model, never executed.
        request = llm.calls[0]["messages"]
        model_blocks = [
            block
            for message in request
            if message["role"] == "user" and isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") == "tool_result"
        ]
        older_result = next(
            block
            for block in model_blocks
            if block["tool_use_id"] == "toolu_older_stale"
        )
        assert older_result["is_error"] is True
        assert "interrupted" in older_result["content"][0]["text"].lower()
