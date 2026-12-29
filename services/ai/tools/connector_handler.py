"""ConnectorToolHandler: discovers and dispatches connector actions."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, TypedDict
from urllib.parse import urlencode

import httpx
from callers import caller_headers
from anthropic.types import ToolParam

from db.connection import get_db_pool
from db.documents import DocumentsRepository
from db.models import Source, filter_sources_for_user, parse_allowed_action_origins
from tools.omni_tool_result import OAuthRequiredPayload, encode_oauth_required
from tools.registry import ToolCallSource, ToolContext, ToolResult
from tools.sandbox import (
    is_textual_content_type,
    text_result_or_sandbox,
    write_binary_to_sandbox,
)

logger = logging.getLogger(__name__)

_TOOL_NAME_SAFE_RE = re.compile(r"[^a-zA-Z0-9_]")

SourceMode = Literal["read", "write"]
# Maps source_id -> list of modes allowed for that source.
SourceFilter = dict[str, list[SourceMode]]
ConnectorCatalog = list[dict[str, object]]


def connector_catalog_from_payload(payload: object) -> ConnectorCatalog:
    if not isinstance(payload, list):
        raise TypeError("connector-manager /connectors response must be a list")

    catalog: ConnectorCatalog = []
    for item in payload:
        if not isinstance(item, Mapping) or any(
            not isinstance(key, str) for key in item
        ):
            raise TypeError(
                "connector-manager /connectors response contains a non-object item"
            )
        catalog.append(dict(item))
    return catalog


def action_is_available_for_source(source: Source, action_origin: str) -> bool:
    allowed_origins = parse_allowed_action_origins(source.config)
    return allowed_origins is None or action_origin in allowed_origins


def sources_from_sync_overview_response(payload: object) -> list[Source]:
    if not isinstance(payload, list):
        raise TypeError("connector-manager /sources response must be a list")

    sources: list[Source] = []
    for item in payload:
        if not isinstance(item, Mapping):
            raise TypeError(
                "connector-manager /sources response contains a non-object item"
            )
        source_payload = item["source"]
        if not isinstance(source_payload, Mapping):
            raise TypeError("connector-manager source overview missing source object")
        sources.append(Source.from_row(source_payload))
    return sources


async def fetch_active_sources_from_connector_manager(
    connector_manager_url: str,
    timeout: float = 10.0,
) -> list[Source]:
    """Fetch active source rows, including remote MCP rows.

    Connector-manager's legacy /sources endpoint is sync-overview oriented and
    excludes remote MCP sources because they never sync. Tool prefetch paths must
    use /sources/active so action/resource manifests can join active rows by
    (integration_type, source_type) without re-enabling sync.
    """
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(
            f"{connector_manager_url.rstrip('/')}/sources/active",
            headers=caller_headers(),
        )
        resp.raise_for_status()
        return sources_from_sync_overview_response(resp.json())


class ToolsetSummary(TypedDict):
    source_id: str
    source_type: str
    source_name: str
    tool_count: int
    sample_tool_names: list[str]


@dataclass
class SearchOperator:
    """A search operator declared by a connector."""

    operator: str
    attribute_key: str
    value_type: Literal["text", "person", "datetime"]
    source_type: str
    display_name: str


@dataclass
class ConnectorAction:
    """Internal mapping from LLM tool name to connector action details."""

    source_id: str
    source_type: str
    source_name: str
    action_name: str
    description: str
    input_schema: dict
    mode: SourceMode
    required_scopes: list[str] | None = None
    admin_only: bool = False
    hidden: bool = False
    integration_type: str = "connector"
    origin: Literal["native", "mcp"] = "native"
    # True when the connector declares a per-user OAuth flow (manifest.oauth).
    # Org-only connectors (e.g. Darwinbox) run actions against the org
    # credential and must never surface an OAuth prompt.
    supports_user_oauth: bool = False
    # The connector enforces that this action only affects records within
    # the caller's own authority (e.g. Darwinbox self-service writes), so it
    # may run on the org credential for regular users. Without it, write
    # actions on the org-credential path are admin-only.
    actor_scoped: bool = False


class ConnectorToolHandler:
    """Fetches connector actions and dispatches tool calls to connector-manager."""

    def __init__(
        self,
        connector_manager_url: str,
        user_id: str,
        prefetched_sources: list[Source] | None = None,
        source_filter: SourceFilter | None = None,
        action_whitelist: list[str] | None = None,
        documents_repo: DocumentsRepository | None = None,
        sandbox_url: str | None = None,
        is_admin: bool = False,
    ) -> None:
        self._connector_manager_url = connector_manager_url.rstrip("/")
        self._sandbox_url = sandbox_url.rstrip("/") if sandbox_url else None
        self._user_id = user_id
        self._prefetched_sources = prefetched_sources
        self._connector_catalog: ConnectorCatalog | None = None
        self._source_filter = source_filter
        self._action_whitelist = action_whitelist  # ["gmail__send_email"]
        self._documents_repo = documents_repo
        self._is_admin = is_admin
        self._actions: dict[str, ConnectorAction] = {}
        self._tools: list[ToolParam] = []
        self._search_operators: list[SearchOperator] = []
        self._initialized = False

    @property
    def connector_catalog(self) -> ConnectorCatalog | None:
        return self._connector_catalog

    async def _ensure_initialized(self) -> None:
        """Lazily fetch the current connector catalog and actions once per handler."""
        if self._initialized:
            return

        actions = await self._fetch_actions()
        self._build_tools(actions)
        self._initialized = True

    async def _fetch_actions(self) -> list[ConnectorAction]:
        """Fetch available actions from connector-manager.

        The connector-manager exposes GET /connectors which returns connector info
        including manifests with action definitions. We also need active sources
        to map source_id.
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                # Fetch connector info (includes manifests)
                connectors_resp = await client.get(
                    f"{self._connector_manager_url}/connectors",
                    headers=caller_headers(),
                )
                connectors_resp.raise_for_status()
                # connector-manager lists manifests in Redis SCAN order, which can
                # change between requests. A fixed order keeps the tool list, and
                # so the provider's prompt cache, the same across turns.
                connectors = sorted(
                    connector_catalog_from_payload(connectors_resp.json()),
                    key=lambda c: (str(c.get("source_type")), str(c.get("url"))),
                )

                # Use pre-fetched sources if available, otherwise fetch from connector-manager
                if self._prefetched_sources is not None:
                    sources = self._prefetched_sources
                else:
                    sources = await fetch_active_sources_from_connector_manager(
                        self._connector_manager_url
                    )
                sources = filter_sources_for_user(sources, self._user_id)
                self._connector_catalog = connectors

        except Exception as e:
            logger.error(f"Failed to fetch connector info: {e}")
            return []

        # Build a mapping from (integration_type, source_type) to active sources.
        source_by_identity: dict[tuple[str, str], list[Source]] = {}
        for source in sources:
            if source.is_active and not source.is_deleted:
                source_by_identity.setdefault(
                    (source.integration_type, source.source_type), []
                ).append(source)

        # Extract search operators from connector manifests
        search_operators: list[SearchOperator] = []
        for connector in connectors:
            source_type = connector.get("source_type", "")
            manifest = connector.get("manifest")
            integration_type = (
                manifest.get("integration_type", "connector")
                if manifest
                else "connector"
            )
            if not manifest or connector.get("healthy") is False:
                continue

            if (integration_type, source_type) not in source_by_identity:
                continue

            display_name = manifest.get("display_name", source_type)
            for op in manifest.get("search_operators", []):
                operator = op.get("operator")
                attribute_key = op.get("attribute_key")
                if not operator or not attribute_key:
                    continue
                search_operators.append(
                    SearchOperator(
                        operator=operator,
                        attribute_key=attribute_key,
                        value_type=op.get("value_type", "text"),
                        source_type=source_type,
                        display_name=display_name,
                    )
                )

        self._search_operators = search_operators

        # Build action list from connector manifests
        actions: list[ConnectorAction] = []
        for connector in connectors:
            source_type = connector.get("source_type", "")
            manifest = connector.get("manifest")
            integration_type = (
                manifest.get("integration_type", "connector")
                if manifest
                else "connector"
            )
            if not manifest or connector.get("healthy") is False:
                continue

            for source in source_by_identity.get((integration_type, source_type), []):
                source_group = next(
                    (
                        group
                        for group in manifest.get("source_capabilities", [])
                        if group.get("source_id") == source.id
                    ),
                    None,
                )
                source_actions = (
                    list(source_group.get("actions", [])) if source_group else []
                )
                source_action_names = {action.get("name") for action in source_actions}
                # Legacy actions remain available during migration, but a
                # source-specific definition wins for the same source/name.
                source_actions.extend(
                    action
                    for action in manifest.get("actions", [])
                    if action.get("name") not in source_action_names
                )
                for action_def in source_actions:
                    action_source_types = action_def.get("source_types") or []
                    if action_source_types and source_type not in action_source_types:
                        continue
                    action_origin = action_def.get("origin", "native")
                    if not isinstance(action_origin, str):
                        raise TypeError("connector action origin must be a string")
                    action_name = action_def.get("name")
                    if not isinstance(action_name, str):
                        raise TypeError("connector action name must be a string")
                    if not action_is_available_for_source(source, action_origin):
                        continue
                    actions.append(
                        ConnectorAction(
                            source_id=source.id,
                            source_type=source_type,
                            source_name=source.name or source_type,
                            action_name=action_name,
                            description=action_def.get("description", ""),
                            input_schema=action_def.get(
                                "input_schema", {"type": "object", "properties": {}}
                            ),
                            mode=action_def.get("mode", "write"),
                            required_scopes=action_def.get("required_scopes"),
                            admin_only=action_def.get("admin_only", False),
                            hidden=action_def.get("hidden", False),
                            actor_scoped=action_def.get("actor_scoped", False),
                            integration_type=integration_type,
                            origin=action_origin,
                            supports_user_oauth=(
                                bool(manifest.get("oauth"))
                                and not action_def.get("admin_only", False)
                                and action_def.get("credential_scope", "user") != "org"
                            ),
                        )
                    )

        logger.info(
            f"Discovered {len(actions)} connector actions for user {self._user_id}"
        )
        return actions

    def _build_tools(self, actions: list[ConnectorAction]) -> None:
        """Convert connector actions to LLM tool format."""
        self._actions.clear()
        self._tools.clear()

        base_name_counts: dict[str, int] = {}
        for action in actions:
            # Hidden actions (e.g. internal setup actions) never appear in
            # chat/agent tool lists, admins included.
            if action.hidden:
                continue

            # Hide admin-only actions (e.g. admin-directory ops) from non-admins.
            if action.admin_only and not self._is_admin:
                continue

            # Writes that would execute with the org-level credential are
            # admin-role-only unless the connector declares the write is
            # server-side actor-scoped (e.g. Darwinbox self-service).
            if (
                action.mode == "write"
                and not action.supports_user_oauth
                and not action.actor_scoped
                and not self._is_admin
            ):
                continue

            # Apply source_filter: skip actions not in allowed sources or modes
            if self._source_filter is not None:
                if action.source_id not in self._source_filter:
                    continue
                if action.mode not in self._source_filter[action.source_id]:
                    continue

            # Namespace: {source_type}__{action_name}
            base_tool_name = f"{action.source_type}__{action.action_name}"

            # Apply action_whitelist: skip actions not in whitelist
            if (
                self._action_whitelist is not None
                and base_tool_name not in self._action_whitelist
            ):
                continue

            occurrence = base_name_counts.get(base_tool_name, 0)
            base_name_counts[base_tool_name] = occurrence + 1
            if occurrence == 0:
                tool_name = base_tool_name
            else:
                source_suffix = _TOOL_NAME_SAFE_RE.sub("_", action.source_id)
                tool_name = f"{base_tool_name}__source_{source_suffix}"
                if tool_name in self._actions:
                    tool_name = f"{tool_name}_{occurrence + 1}"

            self._actions[tool_name] = action

            source_display = action.source_name or action.source_type
            self._tools.append(
                ToolParam(
                    name=tool_name,
                    description=f"[{source_display}] {action.description}",
                    input_schema=action.input_schema,
                )
            )

    @property
    def search_operators(self) -> list[SearchOperator]:
        return self._search_operators

    def get_tools(self) -> list[ToolParam]:
        # Note: caller must await _ensure_initialized() before calling this
        return self._tools

    @property
    def actions(self) -> dict[str, ConnectorAction]:
        """All resolved actions, keyed by namespaced tool name."""
        return self._actions

    def filtered_tools(self, allowed_tool_names: set[str]) -> list[ToolParam]:
        """Subset of tools explicitly loaded into the current session."""
        if not allowed_tool_names:
            return []
        return [tool for tool in self._tools if tool["name"] in allowed_tool_names]

    def list_toolsets(self) -> list[ToolsetSummary]:
        """One entry per source for prompt rendering and tool_search.

        Returns dicts with: source_id, source_type, source_name, tool_count,
        sample_tool_names (up to 3 for the LLM to skim).
        """
        by_source: dict[str, list[ConnectorAction]] = {}
        for _tool_name, action in self._actions.items():
            by_source.setdefault(action.source_id, []).append(action)

        toolsets: list[ToolsetSummary] = []
        for source_id, actions in by_source.items():
            sample = sorted({a.action_name for a in actions})[:3]
            first = actions[0]
            toolsets.append(
                {
                    "source_id": source_id,
                    "source_type": first.source_type,
                    "source_name": first.source_name,
                    "tool_count": len(actions),
                    "sample_tool_names": sample,
                }
            )
        toolsets.sort(key=lambda t: (t["source_type"], t["source_name"]))
        return toolsets

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in self._actions

    def requires_approval(self, tool_name: str) -> bool:
        action = self._actions.get(tool_name)
        if not action:
            return True
        # Every write action requires interactive approval, regardless of
        # source filters or action whitelists.
        if self._source_filter is not None or self._action_whitelist is not None:
            return False if action.mode == "read" else True
        return action.mode == "write"

    def tool_call_source(self, tool_name: str) -> ToolCallSource | None:
        action = self._actions.get(tool_name)
        if action is None:
            return None
        return ToolCallSource(
            source_id=action.source_id,
            source_type=action.source_type,
            source_name=action.source_name,
            action_name=action.action_name,
            description=action.description,
            is_write=action.mode == "write",
            uses_shared_account=action.admin_only
            or not (action.supports_user_oauth or action.actor_scoped),
        )

    async def check_oauth_required(
        self, tool_name: str, _tool_input: dict, context: ToolContext
    ) -> OAuthRequiredPayload | None:
        action = self._actions.get(tool_name)
        if (
            action is None
            or action.admin_only
            # Actions that run on the org credential (admin-only, org-scoped,
            # or connectors without a per-user OAuth flow) never surface an
            # OAuth prompt — skip the credential/scopes queries entirely.
            or not action.supports_user_oauth
            or context.user_id is None
            or context.skip_permission_check
        ):
            return None

        pool = await get_db_pool()
        async with pool.acquire() as conn:
            user_credential = await conn.fetchrow(
                """
                SELECT id, provider, config
                FROM service_credentials
                WHERE source_id = $1 AND user_id = $2
                LIMIT 1
                """,
                action.source_id,
                context.user_id,
            )
            if user_credential is not None:
                # None = connector has not declared action-level scopes.
                # Fall back to original behavior: credential existence is
                # sufficient and Omni does not attempt incremental consent.
                if action.required_scopes is None:
                    return None

                required_scopes = set(action.required_scopes)
                config = user_credential["config"] or {}
                if isinstance(config, str):
                    try:
                        config = json.loads(config)
                    except json.JSONDecodeError:
                        config = {}
                if not isinstance(config, Mapping):
                    config = {}
                granted_scopes = set(config.get("granted_scopes") or [])
                missing_scopes = sorted(required_scopes - granted_scopes)
                if not missing_scopes:
                    return None

                provider = user_credential["provider"]
                if not provider:
                    return None
                query = urlencode(
                    {
                        "source_id": action.source_id,
                        "flow": "user_write",
                        "required_scopes": ",".join(missing_scopes),
                    }
                )
                return OAuthRequiredPayload(
                    source_id=action.source_id,
                    source_type=action.source_type,
                    provider=provider,
                    oauth_start_url=f"/api/oauth/start?{query}",
                )

            source_row = await conn.fetchrow(
                """
                SELECT integration_type, config
                FROM sources
                WHERE id = $1
                LIMIT 1
                """,
                action.source_id,
            )
            org_credential = await conn.fetchrow(
                """
                SELECT provider
                FROM service_credentials
                WHERE source_id = $1 AND user_id IS NULL
                LIMIT 1
                """,
                action.source_id,
            )

        if source_row and source_row["integration_type"] == "remote_mcp":
            config = source_row["config"] or {}
            if isinstance(config, str):
                try:
                    config = json.loads(config)
                except json.JSONDecodeError:
                    config = {}
            if not isinstance(config, dict) or config.get("auth_type") != "oauth":
                return None
            provider = "remote_mcp"
        else:
            if org_credential is None:
                return None
            provider = org_credential["provider"]

        if not provider:
            return None

        return OAuthRequiredPayload(
            source_id=action.source_id,
            source_type=action.source_type,
            provider=provider,
            oauth_start_url=f"/api/oauth/start?source_id={action.source_id}",
        )

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        action = self._actions.get(tool_name)
        if not action:
            return ToolResult(
                content=[
                    {"type": "text", "text": f"Unknown connector tool: {tool_name}"}
                ],
                is_error=True,
            )

        logger.info(
            f"Executing connector action: {action.action_name} on source {action.source_id}"
        )

        # If this action references a document, check user permissions
        document_id = tool_input.get("document_id")
        if document_id and self._documents_repo and not context.skip_permission_check:
            user_email = context.user_email
            if user_email is None:
                return ToolResult(
                    content=[
                        {
                            "type": "text",
                            "text": f"Document not found: {document_id}",
                        }
                    ],
                    is_error=True,
                )
            doc = await self._documents_repo.get_by_id(
                document_id,
                user_email=user_email,
                user_groups=context.user_groups,
            )
            if doc is None:
                return ToolResult(
                    content=[
                        {
                            "type": "text",
                            "text": f"Document not found: {document_id}",
                        }
                    ],
                    is_error=True,
                )

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                response = await client.post(
                    f"{self._connector_manager_url}/action",
                    headers=caller_headers(),
                    json={
                        "source_id": action.source_id,
                        "user_id": self._user_id,
                        "action": action.action_name,
                        "params": tool_input,
                    },
                )

                # 412 = needs_user_auth: the user has no per-user credential for an
                # org-wide source. Surface a structured envelope so chat.py can
                # pause the agent loop and the chat UI can render a "Connect
                # <provider>" card instead of a raw error.
                if response.status_code == 412:
                    body = response.json()
                    provider = body.get("provider")
                    oauth_start_url = body.get("oauth_start_url")
                    if not provider or not oauth_start_url:
                        logger.error(
                            f"connector-manager 412 missing provider/oauth_start_url; body={body}"
                        )
                        return ToolResult(
                            content=[
                                {
                                    "type": "text",
                                    "text": (
                                        "This action requires authorization, but the OAuth "
                                        "start URL was not provided by connector-manager."
                                    ),
                                }
                            ],
                            is_error=True,
                        )
                    payload = OAuthRequiredPayload(
                        source_id=action.source_id,
                        source_type=action.source_type,
                        provider=provider,
                        oauth_start_url=oauth_start_url,
                    )
                    return ToolResult(
                        content=[encode_oauth_required(payload)],
                        is_error=False,
                        oauth_required=payload,
                    )

                response.raise_for_status()

                content_type = response.headers.get("content-type", "")

                if "application/json" not in content_type:
                    content_disposition = response.headers.get(
                        "content-disposition", ""
                    )
                    if (
                        is_textual_content_type(content_type)
                        and not content_disposition
                    ):
                        return await text_result_or_sandbox(
                            text=response.text,
                            sandbox_url=self._sandbox_url,
                            chat_id=context.chat_id,
                            file_name=_action_result_file_name(
                                action.action_name, extension="txt"
                            ),
                            description="Action returned text",
                        )
                    if not self._sandbox_url:
                        return ToolResult(
                            content=[
                                {
                                    "type": "text",
                                    "text": "Received file but no sandbox is available to save it.",
                                }
                            ],
                            is_error=True,
                        )
                    file_name = response.headers.get("x-file-name", "download")
                    return await write_binary_to_sandbox(
                        self._sandbox_url,
                        response.content,
                        file_name,
                        context.chat_id,
                    )

                result = response.json()
        except httpx.HTTPStatusError as e:
            logger.error(
                f"Connector action HTTP {e.response.status_code}: {e.response.text}"
            )
            return ToolResult(
                content=[{"type": "text", "text": f"Action failed: {e.response.text}"}],
                is_error=True,
            )
        except Exception as e:
            # Transport-level errors (ReadError, ConnectError, TimeoutException, etc.)
            # don't carry a response. Don't try to access e.response.
            logger.error(f"Connector action failed: {e}", exc_info=True)
            return ToolResult(
                content=[{"type": "text", "text": f"Action failed: {e}"}],
                is_error=True,
            )

        if result.get("status") == "error":
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": f"Action error: {result.get('error', 'Unknown error')}",
                    }
                ],
                is_error=True,
            )

        result_data = result.get("result", {})
        if not result_data:
            return ToolResult(
                content=[{"type": "text", "text": "Action completed successfully."}]
            )

        return await text_result_or_sandbox(
            text=json.dumps(result_data, indent=2),
            sandbox_url=self._sandbox_url,
            chat_id=context.chat_id,
            file_name=_action_result_file_name(action.action_name, extension="json"),
            description="Action returned JSON",
        )


def _action_result_file_name(action_name: str, *, extension: str) -> str:
    safe_name = "".join(
        char if char.isalnum() or char in ("-", "_") else "_" for char in action_name
    ).strip("_")
    if not safe_name:
        safe_name = "connector_action_result"
    return f"{safe_name}_result.{extension}"
