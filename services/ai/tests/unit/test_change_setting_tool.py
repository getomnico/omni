"""The change_setting tool only reports what omni-web did, and never saves."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from approvals.reviewer import can_skip_approval
from tools.change_setting_handler import CHANGE_SETTING, ChangeSettingHandler
from tools.registry import ToolContext, ToolRegistry


@pytest.mark.parametrize(
    ("is_admin", "settings"),
    [
        (False, ["time_zone", "memory"]),
        (
            True,
            [
                "time_zone",
                "memory",
                "sync_now",
                "syncing",
                "sync_interval",
                "default_model",
            ],
        ),
    ],
)
def test_the_settings_depend_on_the_role(is_admin, settings):
    [tool] = ChangeSettingHandler(is_admin=is_admin).get_tools()
    properties = tool["input_schema"]["properties"]
    assert properties["setting"]["enum"] == settings
    assert ("source_id" in properties) == is_admin


def test_it_always_asks():
    registry = ToolRegistry()
    registry.register(ChangeSettingHandler(is_admin=True))
    assert registry.requires_approval(CHANGE_SETTING)
    assert not can_skip_approval(registry.tool_call_source(CHANGE_SETTING))


@pytest.mark.parametrize(
    ("approval", "text", "is_error"),
    [
        (None, "It isn't known whether", True),
        (SimpleNamespace(answer=None), "It isn't known whether", True),
        (
            SimpleNamespace(answer={"status": "saved", "message": "Done: x."}),
            "Done: x.",
            False,
        ),
        (
            SimpleNamespace(answer={"status": "failed", "message": "Couldn't x."}),
            "Couldn't x.",
            True,
        ),
    ],
)
async def test_it_reports_the_outcome(approval, text, is_error):
    result = await ChangeSettingHandler(is_admin=False).execute(
        CHANGE_SETTING,
        {"setting": "memory", "value": "off"},
        ToolContext(chat_id="c", user_id="u", approval=approval),
    )
    assert result.content[0]["text"].startswith(text)
    assert result.is_error is is_error
