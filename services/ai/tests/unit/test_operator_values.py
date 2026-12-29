"""Search operator values are looked up and cached per user."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

import agents.executor as executor_module
import routers.chat as chat_module
from agents.models import Agent
from db.models import Chat
from state import AppState
from tools.connector_handler import ConnectorToolHandler, SearchOperator
from tools.mcp_capability_handler import McpCapabilityHandler
from tools.meta_handler import MetaToolHandler
from tools.search_handler import fetch_operator_values
from tools.searcher_client import SearcherClient
from tools.skill_handler import SkillHandler

pytestmark = pytest.mark.unit

OPERATORS = [
    SearchOperator("status", "status", "text", "jira", "Jira"),
    SearchOperator("from", "sender", "person", "gmail", "Gmail"),
]


class _Redis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int) -> None:
        self.data[key] = value


def _searcher():
    async def values(keys, *, user_id, admin_access):
        return {key: [f"{key} for {user_id or 'admin'}"] for key in keys}

    return SimpleNamespace(get_attribute_values=AsyncMock(side_effect=values))


@pytest.mark.asyncio
async def test_each_user_gets_their_own_values():
    searcher, redis = _searcher(), _Redis()

    async def fetch(user_id: str | None, admin_access: bool = False):
        return await fetch_operator_values(
            searcher,
            OPERATORS,
            user_id=user_id,
            admin_access=admin_access,
            redis_client=redis,
        )

    for _ in range(2):
        assert await fetch("alice") == {"status": ["status for alice"]}
        assert await fetch("bob") == {"status": ["status for bob"]}
        assert await fetch(None, admin_access=True) == {"status": ["status for admin"]}

    assert searcher.get_attribute_values.await_count == 3


@pytest.mark.asyncio
async def test_failed_lookup_is_not_cached():
    redis = _Redis()
    searcher = SimpleNamespace(
        get_attribute_values=AsyncMock(side_effect=RuntimeError("unavailable"))
    )

    values = await fetch_operator_values(
        searcher, OPERATORS, user_id="alice", admin_access=False, redis_client=redis
    )

    assert values == {}
    assert redis.data == {}


@pytest.fixture
def lookups(monkeypatch) -> AsyncMock:
    """Record how the registries ask for operator values, without real services."""

    async def initialized(self) -> None:
        self._initialized = True
        self._search_operators = OPERATORS
        self._actions = {}

    lookup = AsyncMock(return_value={})
    monkeypatch.setattr(
        chat_module, "_fetch_sources_from_connector_manager", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(ConnectorToolHandler, "_ensure_initialized", initialized)
    monkeypatch.setattr(ConnectorToolHandler, "actions", {"tool": None})
    monkeypatch.setattr(ConnectorToolHandler, "list_toolsets", lambda self: ["toolset"])
    monkeypatch.setattr(McpCapabilityHandler, "refresh", AsyncMock())
    monkeypatch.setattr(MetaToolHandler, "publish_tool_capabilities", AsyncMock())
    for name in (
        "refresh_library_skills",
        "refresh_connector_skills",
        "publish_skill_capabilities",
    ):
        monkeypatch.setattr(SkillHandler, name, AsyncMock())
    monkeypatch.setattr(
        executor_module.UsersRepository, "find_by_id", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(chat_module, "fetch_operator_values", lookup)
    monkeypatch.setattr(executor_module, "fetch_operator_values", lookup)
    return lookup


def _agent(agent_type: str) -> Agent:
    now = datetime.now(UTC)
    return Agent(
        id="agent",
        user_id="owner",
        name="Agent",
        instructions="",
        agent_type=agent_type,
        schedule_type="interval",
        schedule_value="60",
        model_id=None,
        allowed_sources=[],
        allowed_actions=[],
        is_enabled=True,
        is_deleted=False,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_chat_uses_the_chat_owner(lookups):
    state = AppState(searcher_tool=SimpleNamespace(client=AsyncMock()))
    await chat_module._build_registry(
        SimpleNamespace(app=SimpleNamespace(state=state)),
        Chat(
            id="c",
            user_id="owner",
            title=None,
            model_id="m",
            created_at=None,
            updated_at=None,
        ),
        is_admin=True,
        loaded_toolsets=set(),
        memory_enabled=False,
        local_folder=None,
    )

    assert lookups.await_args.kwargs["user_id"] == "owner"
    assert lookups.await_args.kwargs["admin_access"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent_type", "admin_access"), [("user", False), ("org", True)]
)
async def test_agents_use_the_same_access_as_their_searches(
    lookups, agent_type: str, admin_access: bool
):
    state = AppState(searcher_tool=SimpleNamespace(client=AsyncMock()))
    agent = _agent(agent_type)

    await executor_module._build_agent_registry(state, agent, [], set())
    await chat_module._build_agent_chat_registry(
        SimpleNamespace(app=SimpleNamespace(state=state)),
        agent,
        is_admin=False,
        user_id="owner",
    )

    assert lookups.await_count == 2
    for call in lookups.await_args_list:
        assert call.kwargs["user_id"] == "owner"
        assert call.kwargs["admin_access"] is admin_access


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("admin_access", "identity"),
    [(False, {"user_id": "alice"}), (True, {"admin_access": "true"})],
)
async def test_client_sends_the_identity(
    monkeypatch, admin_access: bool, identity: dict[str, str]
):
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"attributes": {"status": ["Done"]}})

    monkeypatch.setenv("SEARCHER_URL", "http://searcher.test")
    client = SearcherClient()
    client.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))

    values = await client.get_attribute_values(
        ["status", "team"], user_id="alice", admin_access=admin_access
    )

    assert values == {"status": ["Done"]}
    assert dict(requests[0].url.params) == {
        "keys": "status,team",
        "limit": "25",
        **identity,
    }
