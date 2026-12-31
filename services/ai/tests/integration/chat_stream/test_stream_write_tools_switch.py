"""A source's "Allow write tools" switch holds on the paths that skip asking."""

from __future__ import annotations

import json

import pytest
import respx
from httpx import Response

import routers.chat as chat_module
from db.models import Source
from tests.integration.chat_stream.test_stream_auto_approve import (
    SAFE,
    TOOL_INPUT,
    always_allow,
    approvals,
    of_type,
    one_call,
    run,
    set_mode,
)
from tools import ToolRegistry
from tools.connector_handler import ConnectorToolHandler

pytestmark = pytest.mark.integration

CM_URL = "http://cm.test"
WRITE_TOOL = "jira__edit_issue"
CONNECTORS = [
    {
        "source_type": "jira",
        "manifest": {
            "actions": [
                {"name": "get_issue", "mode": "read"},
                # Actor-scoped so auto-approve may run it without asking.
                {"name": "edit_issue", "mode": "write", "actor_scoped": True},
            ]
        },
    }
]


async def install_connector_registry(
    monkeypatch, *, read_only: bool, user_id: str
) -> ConnectorToolHandler:
    source = Source(
        id="source-1",
        name="Jira",
        source_type="jira",
        is_active=True,
        is_deleted=False,
        config={"read_only": read_only},
        created_by=user_id,
    )
    handler = ConnectorToolHandler(
        connector_manager_url=CM_URL,
        user_id=user_id,
        prefetched_sources=[source],
        is_admin=True,
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{CM_URL}/connectors").mock(
            return_value=Response(200, json=CONNECTORS)
        )
        await handler._ensure_initialized()

    registry = ToolRegistry()
    registry.register(handler)

    async def build_registry(*_args, **_kwargs):
        return chat_module.RegistryResult(
            registry=registry,
            always_on_handlers=[handler],
            connector_handler=handler,
            toolsets=[],
            builtin_toolsets=[],
            sources=[source],
            search_operators=[],
            sources_fetch_succeeded=True,
        )

    monkeypatch.setattr(chat_module, "_build_registry", build_registry)
    return handler


async def run_with_mocked_actions(llm, redis_client, model_id, chat_id):
    with respx.mock(assert_all_called=False, assert_all_mocked=False) as mock:
        action_route = mock.post(f"{CM_URL}/action").mock(
            return_value=Response(200, json={"status": "success", "result": "edited"})
        )
        mock.route().pass_through()
        events = await run(llm, redis_client, model_id, chat_id)
    return events, action_route


def tool_results(llm) -> list[dict]:
    return [
        block
        for call in llm.calls
        for message in call.get("messages", [])
        if isinstance(message.get("content"), list)
        for block in message["content"]
        if block.get("type") == "tool_result"
    ]


@pytest.mark.usefixtures("redis_keys")
class TestWriteToolsSwitch:
    async def test_switch_off_hides_write_tools(self, seeded_chat, monkeypatch):
        _chat_id, user_id, _model_id = seeded_chat
        handler = await install_connector_registry(
            monkeypatch, read_only=True, user_id=user_id
        )

        assert set(handler.actions) == {"jira__get_issue"}
        offered = handler.filtered_tools({WRITE_TOOL, "jira__get_issue"})
        assert [tool["name"] for tool in offered] == ["jira__get_issue"]

    @pytest.mark.parametrize("skip_asking", ["auto_approve", "always_allow"])
    async def test_switch_off_never_runs_a_write(
        self, seeded_chat, redis_client, db_pool, monkeypatch, skip_asking
    ):
        chat_id, user_id, model_id = seeded_chat
        if skip_asking == "auto_approve":
            await set_mode(db_pool, chat_id, "auto")
        else:
            await always_allow(db_pool, user_id)
        await install_connector_registry(monkeypatch, read_only=True, user_id=user_id)
        # No replies: the approval check must not run for a tool that isn't offered.
        llm = one_call(model_id, [])
        llm.responses[0][1]["name"] = WRITE_TOOL

        events, action_route = await run_with_mocked_actions(
            llm, redis_client, model_id, chat_id
        )

        assert not action_route.called
        assert of_type(events, "approval_required") == []
        assert of_type(events, "tool_approved") == []
        assert await approvals(chat_id) == []
        assert llm.prompts == []
        [result] = tool_results(llm)
        assert result.get("is_error") is True

    async def test_switch_on_runs_the_write_without_asking(
        self, seeded_chat, redis_client, db_pool, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        await set_mode(db_pool, chat_id, "auto")
        await install_connector_registry(monkeypatch, read_only=False, user_id=user_id)
        llm = one_call(model_id, [SAFE])
        llm.responses[0][1]["name"] = WRITE_TOOL

        events, action_route = await run_with_mocked_actions(
            llm, redis_client, model_id, chat_id
        )

        assert action_route.call_count == 1
        assert of_type(events, "approval_required") == []
        [call] = action_route.calls
        body = json.loads(call.request.content)
        assert (body["action"], body["params"]) == ("edit_issue", TOOL_INPUT)
