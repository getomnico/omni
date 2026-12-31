"""The people toolset stays out of the model's tools until it is loaded, and
extensions can add their own tools to it."""

from __future__ import annotations

import respx
from anthropic.types import MessageParam, ToolParam

from extensions import AIExtension, ToolsetHandler
from extensions.registry import set_active_extensions
from state import AppState
from tools.connector_handler import ConnectorToolHandler
from tools.meta_handler import MetaToolHandler, loaded_tools_from_history
from tools.registry import ToolContext, ToolRegistry, ToolResult
from tools.toolsets import PEOPLE_TOOLSET, Toolset, build_builtin_toolsets
from tools.turn_builder import build_turn_tools


class OrgChartStub:
    def get_tools(self) -> list[ToolParam]:
        return [
            {
                "name": "org_chart",
                "description": "Read the org chart.",
                "input_schema": {"type": "object", "properties": {}},
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == "org_chart"

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        return ToolResult(content=[{"type": "text", "text": "Ada reports to Dee."}])


class AddsOrgChart(AIExtension):
    id = "adds-org-chart"

    async def toolset_handlers(self, app_state: AppState) -> list[ToolsetHandler]:
        return [ToolsetHandler(toolset=PEOPLE_TOOLSET, handler=OrgChartStub())]


class AddsToUnknownToolset(AIExtension):
    id = "adds-to-unknown"

    async def toolset_handlers(self, app_state: AppState) -> list[ToolsetHandler]:
        return [ToolsetHandler(toolset="nope", handler=OrgChartStub())]


async def toolsets_with(*extensions: AIExtension) -> list[Toolset]:
    set_active_extensions(list(extensions))
    try:
        return await build_builtin_toolsets(AppState())
    finally:
        set_active_extensions([])


async def no_connectors() -> ConnectorToolHandler:
    handler = ConnectorToolHandler(
        connector_manager_url="http://cm.test",
        user_id="u1",
        prefetched_sources=[],
        is_admin=False,
    )
    with respx.mock(base_url="http://cm.test") as router:
        router.get("/connectors").respond(json=[])
        await handler._ensure_initialized()
    return handler


def names(tools: list[ToolParam]) -> set[str]:
    return {t["name"] for t in tools}


def text(result: ToolResult) -> str:
    return result.content[0]["text"]


async def setup(*extensions: AIExtension):
    toolsets = await toolsets_with(*extensions)
    connectors = await no_connectors()
    loaded: set[str] = set()

    async def on_load(_: set[str]) -> None:
        return None

    meta = MetaToolHandler(
        connector_handler=connectors,
        loaded=loaded,
        on_load=on_load,
        toolsets=toolsets,
    )
    return meta, [meta, *toolsets], loaded


async def test_people_toolset_holds_search_people_without_extensions():
    [people] = await toolsets_with()
    assert people.name == PEOPLE_TOOLSET
    assert people.tool_names() == {"search_people"}


async def test_extensions_add_tools_to_the_people_toolset():
    [people] = await toolsets_with(AddsOrgChart())
    assert people.tool_names() == {"search_people", "org_chart"}


async def test_adding_to_an_unknown_toolset_fails():
    try:
        await toolsets_with(AddsToUnknownToolset())
    except ValueError as e:
        assert "nope" in str(e)
    else:
        raise AssertionError("expected a ValueError")


async def test_people_tools_are_offered_only_after_loading_the_toolset():
    meta, handlers, loaded = await setup(AddsOrgChart())
    first = names(build_turn_tools(handlers, None, loaded))
    assert "load_tool_set" in first
    assert first.isdisjoint({"search_people", "org_chart"})

    result = await meta.execute(
        "load_tool_set", {"toolset": "people"}, ToolContext(chat_id="c", user_id="u")
    )
    assert not result.is_error
    assert "org_chart" in text(result) and "search_people" in text(result)
    assert {"search_people", "org_chart"} <= names(
        build_turn_tools(handlers, None, loaded)
    )


async def test_load_tool_set_names_the_toolsets_it_knows():
    meta, _, _ = await setup()
    [_, _, load_tool_set] = meta.get_tools()
    assert (
        "people"
        in load_tool_set["input_schema"]["properties"]["toolset"]["description"]
    )
    result = await meta.execute(
        "load_tool_set", {"toolset": "nope"}, ToolContext(chat_id="c", user_id="u")
    )
    assert result.is_error and "people" in text(result)


async def test_load_tool_loads_one_people_tool():
    meta, handlers, loaded = await setup(AddsOrgChart())
    await meta.execute(
        "load_tool", {"tool_name": "org_chart"}, ToolContext(chat_id="c", user_id="u")
    )
    turn = names(build_turn_tools(handlers, None, loaded))
    assert "org_chart" in turn and "search_people" not in turn


async def test_tool_search_finds_people_tools_without_connectors():
    meta, _, loaded = await setup(AddsOrgChart())
    result = await meta.execute(
        "tool_search", {"query": "manager chain"}, ToolContext(chat_id="c", user_id="u")
    )
    assert "search_people" in text(result) and "org_chart" in text(result)
    assert loaded == set()

    await meta.execute(
        "tool_search", {"query": "people"}, ToolContext(chat_id="c", user_id="u")
    )
    assert loaded == {"search_people", "org_chart"}


async def test_dispatch_goes_through_the_toolset():
    [people] = await toolsets_with(AddsOrgChart())
    registry = ToolRegistry()
    registry.register(people)
    result = await registry.execute(
        "org_chart", {}, ToolContext(chat_id="c", user_id="u")
    )
    assert text(result) == "Ada reports to Dee."


async def test_a_resumed_chat_keeps_the_loaded_people_tools():
    toolsets = await toolsets_with(AddsOrgChart())
    messages: list[MessageParam] = [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "load_tool_set",
                    "input": {"toolset": "people"},
                }
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}],
        },
    ]
    assert loaded_tools_from_history(messages, await no_connectors(), toolsets) == {
        "search_people",
        "org_chart",
    }
