"""MCP tool curation, dispatch and OAuth catalog loading."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.types import ListToolsResult, Tool, ToolAnnotations

from omni_connector import (
    ActionDefinition,
    ActionResponse,
    Connector,
    HttpMcpServer,
    McpToolPolicy,
    OAuthCredentialReadyRequest,
    Source,
    SyncContext,
)
from omni_connector.mcp_adapter import McpAdapter
from omni_connector.server import create_app


def _tool(
    name: str,
    *,
    read_only: bool | None = None,
    destructive: bool | None = None,
) -> Tool:
    annotations = (
        None
        if read_only is None and destructive is None
        else ToolAnnotations(readOnlyHint=read_only, destructiveHint=destructive)
    )
    return Tool(
        name=name,
        description=f"{name} tool",
        inputSchema={"type": "object", "properties": {}},
        annotations=annotations,
    )


class FakeSession:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = tools

    async def list_tools(self) -> ListToolsResult:
        return ListToolsResult(tools=self._tools)


CATALOG = [
    _tool("search", read_only=True),
    _tool("create_issue"),
    _tool("update_issue", read_only=False, destructive=False),
    _tool("delete_issue", read_only=False, destructive=True),
    _tool("delete_comment", destructive=True),
    _tool("list_mislabelled", read_only=False),
    _tool("admin_reset"),
]


async def _curated(policy: McpToolPolicy) -> dict[str, str]:
    adapter = McpAdapter(HttpMcpServer(url="http://mcp.test/mcp"), policy)
    actions = await adapter._fetch_actions(FakeSession(CATALOG))  # type: ignore[arg-type]
    return {action.name: action.mode for action in actions}


class TestToolCuration:
    async def test_default_policy_modes_and_destructive_hiding(self) -> None:
        assert await _curated(McpToolPolicy()) == {
            "search": "read",
            "create_issue": "write",
            "update_issue": "write",
            "list_mislabelled": "write",
            "admin_reset": "write",
        }

    async def test_hidden_tools_are_left_out(self) -> None:
        modes = await _curated(McpToolPolicy(hidden_tools=frozenset({"admin_reset"})))
        assert "admin_reset" not in modes
        assert "create_issue" in modes

    async def test_allowlist_limits_tools_and_allows_destructive(self) -> None:
        modes = await _curated(
            McpToolPolicy(allowed_tools=frozenset({"search", "delete_issue"}))
        )
        assert modes == {"search": "read", "delete_issue": "write"}

    async def test_hidden_beats_allowlist(self) -> None:
        modes = await _curated(
            McpToolPolicy(
                allowed_tools=frozenset({"search", "create_issue"}),
                hidden_tools=frozenset({"create_issue"}),
            )
        )
        assert modes == {"search": "read"}

    async def test_destructive_allowed_explicitly(self) -> None:
        modes = await _curated(
            McpToolPolicy(allowed_destructive_tools=frozenset({"delete_comment"}))
        )
        assert modes["delete_comment"] == "write"
        assert "delete_issue" not in modes

    async def test_mode_overrides(self) -> None:
        modes = await _curated(
            McpToolPolicy(
                mode_overrides={"list_mislabelled": "read", "search": "write"}
            )
        )
        assert modes["list_mislabelled"] == "read"
        assert modes["search"] == "write"

    def test_read_only_tool_is_never_treated_as_destructive(self) -> None:
        mode = McpToolPolicy().tool_mode(
            "odd", read_only_hint=True, destructive_hint=True
        )
        assert mode == "read"


class FakeAdapter:
    def __init__(self, actions: list[ActionDefinition]) -> None:
        self._actions = actions
        self.calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self.discover_auth: dict[str, Any] | None = None

    @property
    def _has_cached_catalog(self) -> bool:
        return self.discover_auth is not None

    async def discover(self, **auth: Any) -> None:
        self.discover_auth = auth

    async def get_action_definitions(self, **auth: Any) -> list[ActionDefinition]:
        return self._actions

    async def get_resource_definitions(self, **auth: Any) -> list[Any]:
        return []

    async def get_prompt_definitions(self, **auth: Any) -> list[Any]:
        return []

    async def execute_tool(
        self, name: str, arguments: dict[str, Any], **auth: Any
    ) -> ActionResponse:
        self.calls.append((name, arguments, auth))
        return ActionResponse.success({"tool": name})


class McpConnector(Connector):
    def __init__(self, adapter: FakeAdapter) -> None:
        super().__init__()
        self._mcp_adapter = adapter  # type: ignore[assignment]
        self.native_calls: list[str] = []

    @property
    def name(self) -> str:
        return "mcp-test"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def source_types(self) -> list[str]:
        return ["mcp_test"]

    @property
    def mcp_server(self) -> HttpMcpServer:
        return HttpMcpServer(url="http://mcp.test/mcp")

    @property
    def actions(self) -> list[ActionDefinition]:
        return [ActionDefinition(name="native_lookup", description="native")]

    def prepare_mcp_headers(self, credentials: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {credentials['credentials']['access_token']}"}

    def validate_mcp_action(
        self, action: str, params: dict[str, Any], source: Source | None
    ) -> None:
        if params.get("repo") == "forbidden":
            raise ValueError("repo is outside this source")

    async def sync(
        self,
        source_config: dict[str, Any],
        credentials: dict[str, Any],
        checkpoint: dict[str, Any] | None,
        ctx: SyncContext,
    ) -> None:
        return None

    async def execute_action(
        self,
        action: str,
        params: dict[str, Any],
        credentials: dict[str, Any],
        source: Source | None = None,
        actor_email: str | None = None,
    ):
        if action == "native_lookup":
            self.native_calls.append(action)
            return ActionResponse.success({"native": True}).to_response()
        return await super().execute_action(
            action, params, credentials, source=source, actor_email=actor_email
        )


USER_CREDENTIALS = {"credentials": {"access_token": "user-token"}, "user_id": "u1"}


@pytest.fixture
def adapter() -> FakeAdapter:
    return FakeAdapter(
        [
            ActionDefinition(name="create_issue", description="d", origin="mcp"),
            ActionDefinition(name="native_lookup", description="d", origin="mcp"),
        ]
    )


@pytest.fixture
def connector(adapter: FakeAdapter) -> McpConnector:
    return McpConnector(adapter)


@pytest.fixture
def client(connector: McpConnector, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CONNECTOR_MANAGER_URL", "http://localhost:9000")
    monkeypatch.setenv("CONNECTOR_HOST_NAME", "localhost")
    monkeypatch.setenv("PORT", "8000")
    return TestClient(create_app(connector))


class TestMcpDispatch:
    def test_tool_runs_with_the_request_credential(
        self, client: TestClient, adapter: FakeAdapter
    ) -> None:
        response = client.post(
            "/action",
            json={
                "action": "create_issue",
                "params": {"repo": "omni"},
                "credentials": USER_CREDENTIALS,
            },
        )
        assert response.status_code == 200
        assert adapter.calls == [
            (
                "create_issue",
                {"repo": "omni"},
                {"headers": {"Authorization": "Bearer user-token"}},
            )
        ]

    def test_validation_hook_refuses_before_dispatch(
        self, client: TestClient, adapter: FakeAdapter
    ) -> None:
        response = client.post(
            "/action",
            json={
                "action": "create_issue",
                "params": {"repo": "forbidden"},
                "credentials": USER_CREDENTIALS,
            },
        )
        assert response.status_code == 400
        assert response.json()["error"] == "repo is outside this source"
        assert adapter.calls == []

    def test_tool_outside_catalog_is_not_dispatched(
        self, client: TestClient, adapter: FakeAdapter
    ) -> None:
        response = client.post(
            "/action",
            json={
                "action": "delete_issue",
                "params": {},
                "credentials": USER_CREDENTIALS,
            },
        )
        assert response.status_code == 404
        assert adapter.calls == []

    def test_native_action_wins_over_mcp_tool(
        self, client: TestClient, connector: McpConnector, adapter: FakeAdapter
    ) -> None:
        response = client.post(
            "/action",
            json={
                "action": "native_lookup",
                "params": {},
                "credentials": USER_CREDENTIALS,
            },
        )
        assert response.status_code == 200
        assert connector.native_calls == ["native_lookup"]
        assert adapter.calls == []

    async def test_execute_action_delegates_mcp_tools(
        self, connector: McpConnector, adapter: FakeAdapter
    ) -> None:
        response = await connector.execute_action(
            "create_issue", {"repo": "omni"}, USER_CREDENTIALS
        )
        assert response.status_code == 200
        assert [call[0] for call in adapter.calls] == ["create_issue"]

    async def test_oauth_credential_ready_loads_catalog(
        self, connector: McpConnector, adapter: FakeAdapter
    ) -> None:
        changed = await connector.oauth_credential_ready(
            OAuthCredentialReadyRequest(
                source_id="src_1",
                user_id="u1",
                provider="github",
                flow="user_write",
                credentials=USER_CREDENTIALS,
            )
        )
        assert changed is True
        assert adapter.discover_auth == {
            "headers": {"Authorization": "Bearer user-token"}
        }
