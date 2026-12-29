"""save_memory is always offered; the other memory tools wait for their toolset."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import routers.chat as chat_module
from db.models import Chat
from state import AppState
from tests.unit.test_builtin_toolsets import names, text
from tools.meta_handler import MetaToolHandler
from tools.registry import ToolContext
from tools.turn_builder import build_turn_tools

MEMORY_TOOLS = {"save_memory", "search_memory", "delete_memory"}
CONTEXT = ToolContext(chat_id="c", user_id="u")


@pytest.fixture
def app_state(monkeypatch) -> AppState:
    monkeypatch.setattr(
        chat_module, "_fetch_sources_from_connector_manager", AsyncMock(return_value=[])
    )

    async def initialized(self) -> None:
        self._initialized = True

    for handler in (chat_module.ConnectorToolHandler, chat_module.McpCapabilityHandler):
        name = "_ensure_initialized" if "Connector" in handler.__name__ else "refresh"
        monkeypatch.setattr(handler, name, initialized)
    for name in ("refresh_library_skills", "refresh_connector_skills"):
        monkeypatch.setattr(chat_module.SkillHandler, name, AsyncMock())
    monkeypatch.setattr(
        chat_module.SkillHandler, "publish_skill_capabilities", AsyncMock()
    )
    return AppState(searcher_tool=SimpleNamespace(client=AsyncMock()))


async def build(app_state: AppState, loaded: set[str], **options):
    chat = Chat(
        id="c", user_id="u", title=None, model_id="m", created_at=None, updated_at=None
    )
    return await chat_module._build_registry(
        SimpleNamespace(app=SimpleNamespace(state=app_state)),
        chat,
        is_admin=False,
        loaded_toolsets=loaded,
        local_folder=None,
        **options,
    )


def offered(result, loaded: set[str]) -> set[str]:
    tools = build_turn_tools(
        result.always_on_handlers, result.connector_handler, loaded
    )
    return names(tools) & MEMORY_TOOLS


def meta_of(result) -> MetaToolHandler:
    return next(h for h in result.always_on_handlers if isinstance(h, MetaToolHandler))


async def test_only_save_is_offered_until_the_toolset_is_loaded(app_state):
    loaded: set[str] = set()
    result = await build(app_state, loaded, memory_enabled=True)
    assert offered(result, loaded) == {"save_memory"}

    answer = await meta_of(result).execute(
        "load_tool_set", {"toolset": "memory"}, CONTEXT
    )
    assert not answer.is_error
    assert offered(result, loaded) == MEMORY_TOOLS


async def test_tool_search_finds_the_toolset(app_state):
    result = await build(app_state, set(), memory_enabled=True)
    answer = await meta_of(result).execute(
        "tool_search", {"query": "forget this"}, CONTEXT
    )
    assert "delete_memory" in text(answer)


async def test_nothing_is_offered_when_memory_is_off(app_state):
    loaded: set[str] = set()
    result = await build(app_state, loaded, memory_enabled=False)
    answer = await meta_of(result).execute(
        "load_tool_set", {"toolset": "memory"}, CONTEXT
    )
    assert answer.is_error
    assert offered(result, loaded) == set()


async def test_sub_agents_can_only_search(app_state):
    loaded: set[str] = set()
    result = await build(app_state, loaded, memory_enabled=True, for_subagent=True)
    assert offered(result, loaded) == set()
    await meta_of(result).execute("load_tool_set", {"toolset": "memory"}, CONTEXT)
    assert offered(result, loaded) == {"search_memory"}
    for tool in ("save_memory", "delete_memory"):
        assert (await result.registry.execute(tool, {}, CONTEXT)).is_error
