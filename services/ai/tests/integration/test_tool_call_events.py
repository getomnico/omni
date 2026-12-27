"""``on_tool_call`` from background agent runs."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import db.connection
from agents.executor import execute_agent
from agents.repository import AgentRepository
from extensions.registry import set_active_extensions
from tests.helpers import create_mock_llm_multi, create_test_user
from tests.integration.test_background_agents import (
    _build_app_state,
    create_test_agent,
)
from tests.unit.test_tool_call_events import MARKER, Recorder

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_env(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    monkeypatch.setenv("SANDBOX_URL", "")


@pytest.fixture
def recorder():
    recorder = Recorder()
    set_active_extensions([recorder])
    yield recorder
    set_active_extensions([])


@pytest.mark.parametrize("agent_type", ["user", "org"])
async def test_agent_run_reaches_the_hook_once(db_pool, recorder, agent_type):
    user_id, email = await create_test_user(db_pool)
    agent_id = await create_test_agent(db_pool, user_id, agent_type)
    agent = await AgentRepository(pool=db_pool).get_agent(agent_id)
    assert agent is not None

    mock_llm = create_mock_llm_multi(
        [("tool_call", {"query": MARKER}), ("text", "Done.")]
    )
    searcher = AsyncMock()
    run = await execute_agent(agent, _build_app_state(mock_llm, searcher))

    assert run.status == "completed", run.error_message
    [event] = recorder.events
    assert event.agent_id == agent_id
    assert event.agent_run_id == run.id
    assert event.chat_id is None
    assert event.tool_call_id is not None
    expected = (user_id, email) if agent_type == "user" else (None, None)
    assert (event.user_id, event.user_email) == expected
    assert MARKER not in repr(event)
