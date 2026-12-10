"""Usage gates from extensions applied to background agent runs."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import db.connection
from agents.executor import execute_agent
from agents.repository import AgentRepository
from services.usage import UsagePurpose
from tests import fake_extensions
from tests.fake_extensions import loaded_extensions
from tests.helpers import create_mock_llm_multi, create_test_user
from tests.integration.test_background_agents import (
    _build_app_state,
    create_test_agent,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_env(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    monkeypatch.setenv("SANDBOX_URL", "")


async def test_deny_fails_agent_run_with_reason(db_pool, monkeypatch):
    user_id, _ = await create_test_user(db_pool)
    agent_id = await create_test_agent(db_pool, user_id)
    agent = await AgentRepository(pool=db_pool).get_agent(agent_id)
    assert agent is not None

    mock_llm = create_mock_llm_multi([("text", "Should never be sent.")])
    stream_calls: list[dict] = []
    real_stream = mock_llm.stream_response

    def recording_stream(*args, **kwargs):
        stream_calls.append(kwargs)
        return real_stream(*args, **kwargs)

    mock_llm.stream_response = recording_stream
    searcher = AsyncMock()
    app_state = _build_app_state(mock_llm, searcher)

    async with loaded_extensions(monkeypatch, app_state, "DenyingExtension"):
        run = await execute_agent(agent, app_state)
        [gate_call] = fake_extensions.gate_calls

    assert run.status == "failed"
    assert run.error_message == fake_extensions.DENY_REASON
    assert stream_calls == []
    assert gate_call.purpose == UsagePurpose.AGENT_RUN
    assert gate_call.agent_id == agent_id
    assert gate_call.agent_run_id == run.id
