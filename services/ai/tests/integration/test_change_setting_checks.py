"""Changes the user is never asked about, because they can't or needn't be made."""

from __future__ import annotations

import pytest
from ulid import ULID

from db.models import UserConfiguration
from memory.mode import MemoryMode
from tests.integration.test_settings_tools import (
    NOON,
    add_run,
    add_source,
    pool,
    user_id,
)
from tools.change_setting_handler import CHANGE_SETTING, ChangeSettingHandler
from tools.registry import ToolContext

__all__ = ["pool", "user_id"]

pytestmark = pytest.mark.integration


async def problem(
    user_id: str,
    setting: str,
    *,
    is_admin: bool = True,
    own: UserConfiguration | None = None,
    **tool_input,
) -> str | None:
    return await ChangeSettingHandler(is_admin=is_admin).input_problem(
        CHANGE_SETTING,
        {"setting": setting, **tool_input},
        ToolContext(chat_id="c", user_id=user_id, user_configuration=own),
    )


async def test_users_change_only_their_own_settings(db_pool, user_id):
    source = await add_source(db_pool, user_id)
    own = UserConfiguration(timezone="UTC", memory_mode=MemoryMode.ON)

    async def ask(setting: str, **tool_input) -> str | None:
        return await problem(user_id, setting, is_admin=False, own=own, **tool_input)

    assert await ask("time_zone", value="Europe/Berlin") is None
    assert await ask("memory", value="off") is None
    for setting, value in (("syncing", "off"), ("sync_interval", 60)):
        answer = await ask(setting, value=value, source_id=source)
        assert answer == "Only admins can change this setting."
    assert await ask("sync_now", source_id=source) is not None
    assert await ask("default_model", value="any") is not None


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("time_zone", "UTC"),
        ("time_zone", "Mars/Base"),
        ("time_zone", "../etc/passwd"),
        ("time_zone", ""),
        ("memory", "on"),
        ("memory", "maybe"),
        ("default_model", "missing"),
        ("workspace_auto_approve", "on"),
    ],
)
async def test_no_card_for_bad_or_unchanged_values(user_id, setting, value):
    own = UserConfiguration(timezone="UTC", memory_mode=MemoryMode.ON)
    assert await problem(user_id, setting, own=own, value=value) is not None


async def test_changes_to_a_source(db_pool, user_id):
    active = await add_source(db_pool, user_id)
    paused = await add_source(db_pool, user_id, is_active=False)
    await add_run(db_pool, paused, "completed", NOON)
    never_started = await add_source(db_pool, user_id, is_active=False)
    tools_only = await add_source(db_pool, user_id, sync_enabled=False)
    personal = await add_source(db_pool, user_id, scope="user")

    allowed = [
        ("sync_now", active, {}),
        ("syncing", active, {"value": "off"}),
        ("syncing", paused, {"value": "on"}),
        ("sync_interval", active, {"value": "30"}),
        ("sync_interval", active, {"value": 30}),
    ]
    for setting, source, value in allowed:
        assert await problem(user_id, setting, source_id=source, **value) is None
    refused = [
        ("sync_now", paused, {}),
        ("sync_now", str(ULID()), {}),
        ("sync_now", personal, {}),
        ("sync_now", tools_only, {}),
        ("syncing", active, {"value": "on"}),
        ("syncing", never_started, {"value": "on"}),
        ("sync_interval", active, {"value": "60"}),
        ("sync_interval", active, {"value": "0"}),
        ("sync_interval", active, {"value": "-5"}),
        ("sync_interval", active, {"value": "9" * 20}),
    ]
    for setting, source, value in refused:
        assert await problem(user_id, setting, source_id=source, **value) is not None
