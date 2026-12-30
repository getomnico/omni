"""A sub-agent whose tool list includes a loader can use the connector tools
it loads, and approvals still apply to them."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast

from anthropic.types import MessageParam, ToolParam

from provider_cache import ResolvedModel
from subagents.channel import MainAgentChannel, MainAgentToolHandler
from subagents.dependencies import BuiltSubagentTools, DelegateDependencies
from subagents.models import SubagentRun, SubagentStatus
from subagents.runner import SubagentToolset, _SubagentToolRegistry
from subagents.supervisor import PlannedSubagent, SubagentSupervisor
from tools import ToolContext, ToolRegistry
from tools.connector_handler import ConnectorAction, ConnectorToolHandler

READ_TOOL = "jira__getJiraIssue"
WRITE_TOOL = "jira__addOrEditJiraIssueComment"


class _MetaTools:
    def get_tools(self) -> list[ToolParam]:
        return [
            ToolParam(name=name, description=name, input_schema={"type": "object"})
            for name in ("tool_search", "load_tool", "search")
        ]


def _action(action_name: str, mode: str) -> ConnectorAction:
    return ConnectorAction(
        source_id="src-jira",
        source_type="jira",
        source_name="Jira",
        action_name=action_name,
        description=action_name,
        input_schema={"type": "object", "properties": {}},
        mode=mode,
    )


def _toolset(loaded: set[str]) -> SubagentToolset:
    connector = ConnectorToolHandler(
        connector_manager_url="http://unused", user_id="u1", is_admin=True
    )
    connector._build_tools(
        [_action("getJiraIssue", "read"), _action("addOrEditJiraIssueComment", "write")]
    )
    connector._initialized = True
    registry = ToolRegistry()
    registry.register(connector)
    return SubagentToolset(
        registry=registry,
        always_on_handlers=[_MetaTools()],
        connector_handler=connector,
        loaded_tools=loaded,
    )


def _names(toolset: SubagentToolset, allowed: set[str] | None) -> set[str]:
    return {tool["name"] for tool in toolset.turn_tools(allowed)}


def test_tools_loaded_through_an_allowed_loader_are_usable():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    names = _names(toolset, {"tool_search", "load_tool", "search"})
    assert {READ_TOOL, WRITE_TOOL} <= names


def test_loaded_tools_stay_filtered_without_a_loader_in_the_list():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    names = _names(toolset, {"tool_search", "search"})
    assert READ_TOOL not in names
    assert WRITE_TOOL not in names
    assert "load_tool" not in names


def test_tools_named_in_the_list_need_no_loader():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    assert _names(toolset, {READ_TOOL}) == {READ_TOOL}


def test_a_loaded_write_tool_still_needs_approval():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    channel = MainAgentChannel(run_id="run-1", notify=lambda: None)
    registry = _SubagentToolRegistry(
        toolset,
        {"tool_search", "load_tool", "search"},
        MainAgentToolHandler(channel),
    )
    assert registry.requires_approval(WRITE_TOOL)
    assert not registry.requires_approval(READ_TOOL)


async def test_a_resumed_sub_agent_still_offers_the_tools_it_loaded():
    """After the user approves a loaded write tool, the sub-agent is rebuilt.
    It must still offer that tool, or the approved call can't run."""
    transcript: list[MessageParam] = [
        {"role": "user", "content": "Comment on SCRUM-17"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "load-1",
                    "name": "load_tool",
                    "input": {"tool_name": WRITE_TOOL},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "load-1", "content": "loaded"}
            ],
        },
    ]

    async def build_tools(loaded: set[str]) -> BuiltSubagentTools:
        return BuiltSubagentTools(toolset=_toolset(loaded), sources=[], toolsets=[])

    supervisor = SubagentSupervisor.__new__(SubagentSupervisor)
    supervisor.deps = cast(
        DelegateDependencies,
        SimpleNamespace(
            build_tools=build_tools,
            user_name=None,
            user_email=None,
            user_configuration=None,
            include_web_search=False,
            include_fetch_web_page=False,
            chat_user_id="u1",
            runs_repo=None,
            compactor=None,
            approvals_repo=None,
            approval_reviewer=None,
            redis_client=None,
        ),
    )
    run = SubagentRun(
        id="run-1",
        chat_id="chat-1",
        message_id=None,
        tool_call_id="delegate-1",
        waiting_tool_call_id=None,
        task_index=0,
        title="Comment",
        instructions="Comment on SCRUM-17",
        model_id=None,
        model_name=None,
        allowed_tools=["tool_search", "load_tool"],
        status=SubagentStatus.RUNNING,
        transcript=transcript,
        report=None,
        error=None,
        input_tokens=0,
        output_tokens=0,
        started_at=datetime.now(UTC),
        finished_at=None,
    )
    item = PlannedSubagent(
        model=cast(ResolvedModel, SimpleNamespace(model_name="m")),
        allowed_tools={"tool_search", "load_tool"},
        run=run,
        interventions=[],
    )
    runner = await supervisor._build_runner(
        item,
        MainAgentChannel(run_id=run.id, notify=lambda: None),
        cast(ToolContext, SimpleNamespace()),
        lambda step: None,
    )
    assert WRITE_TOOL in _names(runner.toolset, item.allowed_tools)
