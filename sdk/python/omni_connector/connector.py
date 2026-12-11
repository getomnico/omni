from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from starlette.responses import Response

from .context import SyncContext
from .models import (
    ActionDefinition,
    ActionResponse,
    ConnectorManifest,
    ConnectorSkillDefinition,
    DirectoryTier,
    ManifestSourceContext,
    OAuthCredentialFlow,
    OAuthCredentialReadyRequest,
    OAuthManifestConfig,
    OAuthSourceBinding,
    SearchOperator,
    Source,
)

if TYPE_CHECKING:
    from .mcp_adapter import McpAdapter, McpServer

logger = logging.getLogger(__name__)


class Connector(ABC):
    """Base class for Omni connectors."""

    def __init__(self) -> None:
        self._cancelled_syncs: set[str] = set()
        self._mcp_adapter: McpAdapter | None = None

    @property
    @abstractmethod
    def name(self) -> str:
        """Connector name (e.g., 'google-drive', 'slack')."""
        pass

    @property
    @abstractmethod
    def version(self) -> str:
        """Connector version (semver)."""
        pass

    @property
    @abstractmethod
    def source_types(self) -> list[str]:
        """Source type slugs this connector handles (e.g., ['google_drive', 'gmail'])."""
        pass

    @property
    def display_name(self) -> str:
        """Human-readable display name. Override to customize."""
        return self.name

    @property
    def description(self) -> str:
        """Short description for the UI. Override to customize."""
        return ""

    @property
    def directory_tier(self) -> DirectoryTier | None:
        """How authoritative this connector is about the people it syncs.

        Override on identity provider and HR connectors; ``None`` ranks them
        below both.
        """
        return None

    @property
    def sync_modes(self) -> list[str]:
        """Supported sync modes. Override to customize."""
        return ["full"]

    @property
    def actions(self) -> list[ActionDefinition]:
        """Available connector actions. Override to add actions."""
        return []

    @property
    def search_operators(self) -> list[SearchOperator]:
        """Search operators this connector supports. Override to declare operators."""
        return []

    @property
    def skills(self) -> list[ConnectorSkillDefinition]:
        """Connector-owned skills. Override for connector-specific instructions."""
        return []

    def oauth_config(self) -> OAuthManifestConfig | None:
        """Declare OAuth2 manifest for per-user authorization-code flows.

        Override to enable user-delegated OAuth. The web app's generic OAuth2
        client uses the returned config (auth/token endpoints, scopes, etc.)
        to drive the standard authorization-code flow. Connectors that only
        support service-credential / API-key auth should leave this at None.
        """
        return None

    @property
    def mcp_server(self) -> McpServer | None:
        """Return MCP server config (stdio or Streamable HTTP).

        Override this property to enable MCP support. Return either a
        ``StdioMcpServer`` to spawn a local subprocess MCP server, or an
        ``HttpMcpServer`` to connect to a remote one. The SDK exposes the
        server's tools, resources, and prompts through the Omni protocol.

        Examples::

            from omni_connector import StdioMcpServer, HttpMcpServer

            @property
            def mcp_server(self):
                return StdioMcpServer(
                    command="github-mcp-server",
                    args=["stdio"],
                )

            @property
            def mcp_server(self):
                return HttpMcpServer(url="https://api.example.com/mcp")
        """
        return None

    @property
    def mcp_adapter(self) -> McpAdapter | None:
        if self._mcp_adapter is None:
            server = self.mcp_server
            if server is None:
                return None
            from .mcp_adapter import McpAdapter

            self._mcp_adapter = McpAdapter(server)

        return self._mcp_adapter

    def mcp_server_for_source(self, source: Source | None) -> McpServer | None:
        """Return the MCP endpoint for a selected source."""
        return self.mcp_server

    def mcp_adapter_for_source(self, source: Source | None) -> McpAdapter | None:
        server = self.mcp_server_for_source(source)
        if server is None:
            return None
        if server == self.mcp_server:
            return self.mcp_adapter
        from .mcp_adapter import McpAdapter

        return McpAdapter(server)

    def mcp_adapter_for_credentials(
        self, credentials: dict[str, Any], source: Source | None = None
    ) -> McpAdapter | None:
        """Resolve an adapter for resource and prompt calls."""
        return self.mcp_adapter_for_source(source)

    async def mcp_action_names_for_source(self, source: Source | None) -> set[str]:
        adapter = self.mcp_adapter_for_source(source)
        if adapter is None:
            return set()
        return {action.name for action in await adapter.get_action_definitions()}

    def mcp_skill_for_source(
        self, skill_id: str, source: Source | None
    ) -> ConnectorSkillDefinition | None:
        """Resolve a source-scoped MCP skill, if this connector publishes one."""
        return None

    def mcp_action_allowed(self, action: str, source: Source | None) -> bool:
        """Apply connector/source policy before dispatching an MCP action."""
        return True

    def mcp_authentication_error(self, message: str) -> bool:
        """Return whether an MCP failure requires the user's OAuth reconnect.

        Connectors with provider-specific authentication errors can override
        this without exposing credentials in an HTTP response.
        """
        return False

    def _prepare_mcp_auth(self, credentials: dict[str, Any]) -> dict[str, Any]:
        """Build the env-or-headers kwargs to pass to the MCP adapter.

        Dispatches based on the configured transport: stdio servers receive
        ``env=...`` (from ``prepare_mcp_env``); HTTP servers receive
        ``headers=...`` (from ``prepare_mcp_headers``).
        """
        from .mcp_config import HttpMcpServer

        server = self.mcp_server
        if isinstance(server, HttpMcpServer):
            return {"headers": self.prepare_mcp_headers(credentials)}
        return {"env": self.prepare_mcp_env(credentials)}

    async def bootstrap_mcp(self, credentials: dict[str, Any]) -> None:
        """Discover MCP tools/resources/prompts and cache them.

        Called when credentials first become available (e.g., during initial sync).
        Opens a temporary session, introspects it, caches the results, then
        shuts down. Subsequent manifest builds use the cache.
        """
        adapter = self.mcp_adapter
        if adapter is None:
            logger.debug("bootstrap_mcp: no MCP adapter, skipping")
            return
        logger.info("Bootstrapping MCP: discovering tools")
        try:
            # Authentication is deliberately inside the failure boundary:
            # MCP bootstrap is optional and must not prevent a native sync
            # from starting when a credential is incomplete or unsupported.
            auth = self._prepare_mcp_auth(credentials)
            await adapter.discover(**auth)
        except Exception:
            logger.warning("MCP bootstrap failed", exc_info=True)

    async def validate_oauth_credential(
        self,
        source: Source,
        credentials: dict[str, Any],
        flow: OAuthCredentialFlow,
        metadata: dict[str, Any] | None = None,
    ) -> OAuthSourceBinding | None:
        """Validate a freshly exchanged OAuth credential for a source.

        Connectors may reject credentials that are valid at the provider but
        belong to a different source organization by raising. They may return
        a source binding (e.g. a provider organization identifier) that the
        web app stores under the reserved `source_binding` source config key.
        Return None to accept the credential without binding anything.
        """
        return None

    async def oauth_credential_ready(
        self, request: OAuthCredentialReadyRequest
    ) -> bool:
        """React to a new OAuth credential being stored for this connector.

        Override this to perform provider-specific setup when a user completes
        an OAuth flow (e.g., refresh an authenticated MCP catalog). Return True
        if the connector manifest has changed and should be re-registered.

        The default implementation no-ops and returns False.
        """
        return False

    async def _get_all_actions(self) -> list[ActionDefinition]:
        """Merge manually-defined actions with MCP-derived actions."""
        manual_actions = self.actions
        adapter = self.mcp_adapter
        if adapter is None:
            return manual_actions
        try:
            mcp_actions = await adapter.get_action_definitions()
        except Exception:
            logger.warning("Failed to list MCP tools", exc_info=True)
            return manual_actions
        manual_names = {a.name for a in manual_actions}
        merged = list(manual_actions)
        for action in mcp_actions:
            if action.name not in manual_names:
                # The connector manifest is the source-type boundary used by
                # connector-manager during dispatch. MCP servers do not know
                # Omni source types, so fill them in here rather than relying
                # on an empty list (which is rejected by action dispatch).
                if not action.source_types:
                    action.source_types = list(self.source_types)
                merged.append(action)
        return merged

    def _mcp_prompt_skill(
        self, prompt_name: str, description: str | None
    ) -> ConnectorSkillDefinition:
        return ConnectorSkillDefinition(
            id=f"mcp:{prompt_name}",
            title=prompt_name,
            description=description,
            mcp_prompt=prompt_name,
        )

    async def get_manifest(
        self,
        connector_url: str,
        *,
        source_context: ManifestSourceContext | None = None,
        credentials: dict[str, Any] | None = None,
        force_refresh: bool = False,
    ) -> ConnectorManifest:
        """Return the connector manifest.

        Connector-manager may supply one non-secret source context and an
        authenticated discovery token through GET /manifest headers. Legacy
        connectors ignore both optional values.
        """
        adapter = self.mcp_adapter
        resources = []
        prompts = []
        skills = list(self.skills)
        actions = await self._get_all_actions()
        if adapter is not None:
            try:
                resources = await adapter.get_resource_definitions()
            except Exception:
                logger.warning("Failed to list MCP resources", exc_info=True)
            try:
                prompts = await adapter.get_prompt_definitions()
                manual_skill_ids = {skill.id for skill in skills}
                for prompt in prompts:
                    skill = self._mcp_prompt_skill(prompt.name, prompt.description)
                    if skill.id not in manual_skill_ids:
                        skills.append(skill)
            except Exception:
                logger.warning("Failed to list MCP prompts", exc_info=True)
        return ConnectorManifest(
            name=self.name,
            display_name=self.display_name,
            version=self.version,
            sync_modes=self.sync_modes,
            connector_id=self.name,
            connector_url=connector_url,
            source_types=self.source_types,
            description=self.description,
            actions=actions,
            search_operators=self.search_operators,
            mcp_enabled=adapter is not None,
            mcp_catalog_loaded=(
                adapter._has_cached_catalog if adapter is not None else False
            ),
            resources=resources,
            prompts=prompts,
            skills=skills,
            oauth=self.oauth_config(),
            directory_tier=self.directory_tier,
        )

    @abstractmethod
    async def sync(
        self,
        source_config: dict[str, Any],
        credentials: dict[str, Any],
        checkpoint: dict[str, Any] | None,
        ctx: SyncContext,
    ) -> None:
        """
        Execute a sync operation.

        Args:
            source_config: Source configuration from database
            credentials: Authentication credentials
            checkpoint: Previous successful checkpoint for incremental/resumed syncs
            ctx: Sync context with emit(), complete(), etc.
        """
        pass

    def cancel(self, sync_run_id: str) -> bool:
        """
        Handle cancellation request.

        Returns True if sync was found and marked for cancellation.
        """
        self._cancelled_syncs.add(sync_run_id)
        return True

    def prepare_mcp_env(self, credentials: dict[str, Any]) -> dict[str, str]:
        """Return env vars for a stdio MCP subprocess given Omni credentials.

        Override this to bridge Omni credentials to the env vars your MCP
        server expects. Used only when ``mcp_server`` returns a
        ``StdioMcpServer``. The returned dict is merged into the subprocess env.

        Example::

            def prepare_mcp_env(self, credentials):
                return {"GITHUB_PERSONAL_ACCESS_TOKEN": credentials["token"]}
        """
        return {}

    def prepare_mcp_headers(self, credentials: dict[str, Any]) -> dict[str, str]:
        """Return HTTP headers for a remote MCP server given Omni credentials.

        Override this to inject auth headers (e.g., ``Authorization: Bearer ...``)
        into Streamable HTTP requests. Used only when ``mcp_server`` returns
        an ``HttpMcpServer``.

        Example::

            def prepare_mcp_headers(self, credentials):
                return {"Authorization": f"Bearer {credentials['token']}"}
        """
        return {}

    def prepare_mcp_tool_arguments(
        self, action: str, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Prepare arguments before forwarding an MCP tool call.

        Connectors can override this to adapt values that are meaningful in
        the agent or connector-manager container but not in the MCP process's
        runtime environment.
        """
        return dict(arguments)

    async def execute_action(
        self,
        action: str,
        params: dict[str, Any],
        credentials: dict[str, Any],
        source: Source | None = None,
        actor_email: str | None = None,
    ) -> Response:
        """Execute a non-MCP action. Override in connector subclasses that
        define manifest actions outside of MCP tools."""
        return ActionResponse.not_supported(action).to_response(status_code=404)

    def serve(self, port: int = 8000, host: str = "0.0.0.0") -> None:
        """Start the HTTP server for this connector."""
        import uvicorn

        from .config import SdkConfig
        from .server import create_app

        config = SdkConfig.from_env(port=port)
        app = create_app(self, config=config)
        logger.info("Starting %s connector on %s:%d", self.name, host, port)
        uvicorn.run(app, host=host, port=port)
