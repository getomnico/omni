"""The settings tools wait for their toolset, and admins get more areas."""

from __future__ import annotations

import pytest

from prompts import build_chat_system_prompt
from tests.unit.test_memory_toolset import CONTEXT, app_state, build, meta_of
from tools.settings_handler import GET_SETTINGS, SettingsToolHandler, _clean_error
from tools.turn_builder import build_turn_tools

__all__ = ["app_state"]


def offered(result, loaded: set[str]) -> set[str]:
    tools = build_turn_tools(
        result.always_on_handlers, result.connector_handler, loaded
    )
    return {tool["name"] for tool in tools} & {"get_settings", "get_sync_history"}


async def test_the_tools_are_offered_once_loaded(app_state):
    loaded: set[str] = set()
    result = await build(
        app_state, loaded, memory_enabled=False, can_read_settings=True
    )
    assert offered(result, loaded) == set()
    await meta_of(result).execute("load_tool_set", {"toolset": "settings"}, CONTEXT)
    assert offered(result, loaded) == {"get_settings", "get_sync_history"}


@pytest.mark.parametrize("options", [{}, {"for_subagent": True}])
async def test_the_toolset_is_absent_unless_allowed(app_state, options):
    loaded: set[str] = set()
    result = await build(app_state, loaded, memory_enabled=False, **options)
    answer = await meta_of(result).execute(
        "load_tool_set", {"toolset": "settings"}, CONTEXT
    )
    assert answer.is_error
    assert offered(result, loaded) == set()


def test_the_prompt_mentions_the_toolset_only_when_it_is_there():
    assert 'toolset="settings"' in build_chat_system_prompt([], can_read_settings=True)
    assert 'toolset="settings"' not in build_chat_system_prompt([])


@pytest.mark.parametrize(
    ("is_admin", "areas"),
    [
        (False, ["personal", "connections"]),
        (True, ["personal", "connections", "sources", "models", "workspace"]),
    ],
)
def test_the_areas_depend_on_the_role(is_admin, areas):
    handler = SettingsToolHandler(is_admin=is_admin, running_source_types=None)
    [settings] = [t for t in handler.get_tools() if t["name"] == GET_SETTINGS]
    assert settings["input_schema"]["properties"]["area"]["enum"] == areas


@pytest.mark.parametrize(
    ("message", "cleaned"),
    [
        (
            "GET https://api.example.com/v1?api_key=s3cr3t&page=2 failed: 401",
            "GET https://api.example.com/v1?api_key=[hidden]&page=2 failed: 401",
        ),
        (
            "sent Authorization: Bearer abc.def-123456",
            "sent Authorization: Bearer [hidden]",
        ),
        (
            "connect imaps://ann:hunter2@mail.example.com",
            "connect imaps://[hidden]@mail.example.com",
        ),
        (
            '{"refresh_token": "1//abc", "error": "invalid_grant"}',
            '{"refresh_token": "[hidden]", "error": "invalid_grant"}',
        ),
        ("Invalid token: it has expired", "Invalid token: it has expired"),
    ],
)
def test_credentials_are_hidden_in_errors(message, cleaned):
    assert _clean_error(message) == cleaned


def test_long_errors_are_cut():
    assert _clean_error("x" * 2000) == "x" * 500 + "… (cut)"
