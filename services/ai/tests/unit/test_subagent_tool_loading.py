"""A sub-agent whose tool list includes a loader can use the connector tools
it loads and read their connector skills, and approvals still apply."""

from __future__ import annotations

from anthropic.types import ToolParam

from subagents.runner import SubagentToolset, _SubagentToolRegistry
from tools import ToolRegistry
from tools.connector_handler import ConnectorAction, ConnectorToolHandler

READ_TOOL = "jira__getJiraIssue"
WRITE_TOOL = "jira__addOrEditJiraIssueComment"


class _MetaTools:
    def get_tools(self) -> list[ToolParam]:
        return [
            ToolParam(name=name, description=name, input_schema={"type": "object"})
            for name in (
                "tool_search",
                "load_tool",
                "search",
                "skill_search",
                "load_skill",
            )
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


def test_a_sub_agent_that_can_load_tools_can_read_their_skills():
    toolset = _toolset(set())
    names = _names(toolset, {"tool_search", "load_tool"})
    assert {"skill_search", "load_skill"} <= names


def test_loaded_tools_stay_filtered_without_a_loader_in_the_list():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    names = _names(toolset, {"tool_search", "search"})
    assert READ_TOOL not in names
    assert WRITE_TOOL not in names
    assert "load_tool" not in names
    assert "load_skill" not in names


def test_tools_named_in_the_list_need_no_loader():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    assert _names(toolset, {READ_TOOL}) == {READ_TOOL}


def test_a_loaded_write_tool_still_needs_approval():
    toolset = _toolset({READ_TOOL, WRITE_TOOL})
    registry = _SubagentToolRegistry(toolset, {"tool_search", "load_tool", "search"})
    assert registry.requires_approval(WRITE_TOOL)
    assert not registry.requires_approval(READ_TOOL)
