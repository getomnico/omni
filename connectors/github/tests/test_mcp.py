"""Unit tests for GitHub MCP tools: curation, scoping and credentials (no Docker, no network)."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from mcp.types import ListToolsResult, Tool, ToolAnnotations
from omni_connector import (
    ActionDefinition,
    ActionResponse,
    OAuthCredentialReadyRequest,
    Source,
)

from github_connector.config import MCP_ALLOWED_TOOLS, MCP_TOOLSETS
from github_connector.connector import GitHubConnector

# Names and annotations as github-mcp-server v2.3.0 reports them for MCP_TOOLSETS.
CATALOG: dict[str, str] = json.loads(
    (Path(__file__).parent / "mcp_catalog.json").read_text()
)
USER_CREDENTIALS = {"credentials": {"access_token": "user-token"}, "user_id": "u1"}


class FakeSession:
    async def list_tools(self) -> ListToolsResult:
        tools = []
        for name, kind in CATALOG.items():
            annotations = ToolAnnotations(
                readOnlyHint=kind == "read",
                destructiveHint=True if kind == "destructive" else None,
            )
            tools.append(
                Tool(
                    name=name,
                    description=name,
                    inputSchema={"type": "object", "properties": {}},
                    annotations=annotations,
                )
            )
        return ListToolsResult(tools=tools)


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

    async def execute_tool(
        self, name: str, arguments: dict[str, Any], **auth: Any
    ) -> ActionResponse:
        self.calls.append((name, arguments, auth))
        return ActionResponse.success({"tool": name})


def _source(config: dict[str, Any]) -> Source:
    now = datetime(2026, 1, 1)
    return Source(
        id="src",
        name="GitHub",
        source_type="github",
        config=config,
        is_active=True,
        is_deleted=False,
        scope="org",
        created_at=now,
        updated_at=now,
        created_by="user",
    )


async def _curated() -> dict[str, str]:
    connector = GitHubConnector()
    from omni_connector.mcp_adapter import McpAdapter

    adapter = McpAdapter(connector.mcp_server, connector.mcp_tool_policy)
    actions = await adapter._fetch_actions(FakeSession())  # type: ignore[arg-type]
    return {action.name: action.mode for action in actions}


def test_server_starts_with_curated_toolsets() -> None:
    server = GitHubConnector().mcp_server
    assert server.args == ["stdio", "--toolsets", ",".join(MCP_TOOLSETS)]
    assert "all" not in MCP_TOOLSETS


async def test_everyday_writes_are_exposed_as_write_tools() -> None:
    modes = await _curated()
    for tool in (
        "add_issue_comment",
        "issue_write",
        "create_pull_request",
        "pull_request_review_write",
        "add_comment_to_pending_review",
        "create_branch",
    ):
        assert modes[tool] == "write"


async def test_reads_do_not_need_approval() -> None:
    modes = await _curated()
    for tool in (
        "issue_read",
        "pull_request_read",
        "search_issues",
        "get_file_contents",
    ):
        assert modes[tool] == "read"


async def test_delete_and_admin_tools_are_hidden() -> None:
    modes = await _curated()
    for tool in (
        "delete_file",
        "label_write",
        "discussion_comment_write",
        "actions_run_trigger",
        "merge_pull_request",
        "create_repository",
        "fork_repository",
        "ui_get",
    ):
        assert tool in CATALOG
        assert tool not in modes


def test_allowlist_names_only_tools_the_server_offers() -> None:
    assert MCP_ALLOWED_TOOLS <= set(CATALOG)


def test_skills_are_published_for_github_sources() -> None:
    skills = GitHubConnector().skills
    assert {skill.id for skill in skills} == {"github-read", "github-write"}
    assert all(skill.source_types == ["github"] and skill.content for skill in skills)


@pytest.mark.parametrize(
    "credentials",
    [
        {"token": "tok"},
        {"access_token": "tok"},
        {"credentials": {"access_token": "tok"}},
        {"credentials": {"token": "tok"}, "user_id": "u1"},
    ],
)
def test_token_comes_from_the_request_credential(credentials: dict[str, Any]) -> None:
    assert GitHubConnector().prepare_mcp_env(credentials) == {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "tok"
    }


def _connector_with(adapter: FakeAdapter) -> GitHubConnector:
    connector = GitHubConnector()
    connector._mcp_adapter = adapter  # type: ignore[assignment]
    return connector


def _adapter() -> FakeAdapter:
    return FakeAdapter(
        [
            ActionDefinition(
                name="issue_read", description="d", origin="mcp", mode="read"
            ),
            ActionDefinition(
                name="add_issue_comment", description="d", origin="mcp", mode="write"
            ),
        ]
    )


async def test_read_and_write_calls_run_with_the_users_token() -> None:
    adapter = _adapter()
    connector = _connector_with(adapter)
    source = _source({"repos": ["acme/web"]})

    for action, params in (
        (
            "issue_read",
            {"method": "get", "owner": "acme", "repo": "web", "issue_number": 1},
        ),
        (
            "add_issue_comment",
            {"owner": "acme", "repo": "web", "issue_number": 1, "body": "hi"},
        ),
    ):
        response = await connector.execute_mcp_action(
            action, params, USER_CREDENTIALS, source
        )
        assert response is not None and response.status_code == 200

    assert [call[0] for call in adapter.calls] == ["issue_read", "add_issue_comment"]
    assert all(
        call[2] == {"env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "user-token"}}
        for call in adapter.calls
    )


async def test_call_outside_the_source_scope_is_refused() -> None:
    adapter = _adapter()
    connector = _connector_with(adapter)
    response = await connector.execute_mcp_action(
        "add_issue_comment",
        {"owner": "other", "repo": "secret", "issue_number": 1, "body": "hi"},
        USER_CREDENTIALS,
        _source({"repos": ["acme/web"]}),
    )
    assert response is not None and response.status_code == 400
    assert b"other/secret is outside this source's scope" in response.body
    assert adapter.calls == []


async def test_oauth_credential_loads_the_catalog() -> None:
    adapter = _adapter()
    connector = _connector_with(adapter)
    changed = await connector.oauth_credential_ready(
        OAuthCredentialReadyRequest(
            source_id="src",
            user_id="u1",
            provider="github",
            flow="user_write",
            credentials=USER_CREDENTIALS,
        )
    )
    assert changed is True
    assert adapter.discover_auth == {
        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "user-token"}
    }


SCOPED = {"repos": ["Acme/Web"], "orgs": ["tools"], "users": ["octocat"]}


@pytest.mark.parametrize(
    "action,params",
    [
        ("issue_write", {"owner": "acme", "repo": "web"}),
        ("issue_write", {"owner": "tools", "repo": "anything"}),
        ("get_file_contents", {"owner": "OctoCat", "repo": "hello"}),
        ("get_me", {}),
        ("search_issues", {"query": "repo:acme/web is:open bug"}),
        ("search_code", {"query": 'org:tools "needle"'}),
        ("search_pull_requests", {"query": "bug", "owner": "tools", "repo": "x"}),
        ("search_users", {"query": "alice"}),
    ],
)
def test_in_scope_calls_pass(action: str, params: dict[str, Any]) -> None:
    GitHubConnector().validate_mcp_action(action, params, _source(SCOPED))


@pytest.mark.parametrize(
    "action,params,message",
    [
        ("issue_write", {"owner": "acme", "repo": "api"}, "acme/api is outside"),
        ("issue_write", {"owner": "stranger", "repo": "x"}, "stranger/x is outside"),
        ("list_discussions", {"owner": "acme"}, "Name a repository under acme"),
        ("list_discussions", {"owner": "stranger"}, "stranger is outside"),
        ("search_code", {"query": "needle"}, "searches all of GitHub"),
        ("search_issues", {"query": "repo:acme/api bug"}, "acme/api is outside"),
        ("search_issues", {"query": "bug org:stranger"}, "stranger is outside"),
        ("search_issues", {"query": "repo:acme/web repo:evil/x"}, "evil/x is outside"),
    ],
)
def test_out_of_scope_calls_are_refused(
    action: str, params: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        GitHubConnector().validate_mcp_action(action, params, _source(SCOPED))


def test_source_without_a_scope_allows_everything() -> None:
    connector = GitHubConnector()
    connector.validate_mcp_action(
        "issue_write", {"owner": "x", "repo": "y"}, _source({})
    )
    connector.validate_mcp_action("search_code", {"query": "needle"}, _source({}))
