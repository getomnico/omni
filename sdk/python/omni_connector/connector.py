from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from starlette import status
from starlette.responses import JSONResponse, Response

from .context import SyncContext
from .mcp_config import (
    MCP_AUTH_REQUIRED_MESSAGE,
    MCP_AUTH_STATUS_FILE_ENV,
    HttpMcpServer,
    McpToolPolicy,
)
from .models import (
    ActionDefinition,
    ActionResponse,
    ConnectorManifest,
    ConnectorSkillDefinition,
    ManifestSourceContext,
    OAuthCredentialFlow,
    OAuthCredentialReadyRequest,
    OAuthManifestConfig,
    OAuthSourceBinding,
    SearchOperator,
    Source,
    SourceTypeAliases,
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
    def sync_modes(self) -> list[str]:
        """Supported sync modes. Override to customize."""
        return ["full"]

    @property
    def actions(self) -> list[ActionDefinition]:
        """Available connector actions. Override to add actions."""
        return []

    @property
    def source_type_aliases(self) -> list[SourceTypeAliases]:
        """Names users can type in place of a source type, e.g. `drive` for `google_drive`."""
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
    def mcp_tool_policy(self) -> McpToolPolicy:
        """Which MCP tools this connector exposes, and with which mode.

        Override to restrict the tool list, hide tools, allow tools the
        server marks destructive, or fix the read/write mode of tools a
        vendor marks wrong. See ``McpToolPolicy``.
        """
        return McpToolPolicy()

    @property
    def mcp_adapter(self) -> McpAdapter | None:
        if self._mcp_adapter is None:
            server = self.mcp_server
            if server is None:
                return None
            from .mcp_adapter import McpAdapter

            self._mcp_adapter = McpAdapter(server, self.mcp_tool_policy)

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

        return McpAdapter(server, self.mcp_tool_policy)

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

    def validate_mcp_action(
        self,
        action: str,
        params: dict[str, Any],
        source: Source | None,
    ) -> None:
        """Refuse an MCP tool call before it reaches the MCP server.

        Called with the agent's arguments and the trusted source row before
        every MCP tool dispatch. Raise ``ValueError`` to refuse the call; the
        message is returned to the caller as a 400 action failure.
        """
        return None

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

        The default loads the MCP catalog with the new credential, so tools
        appear as soon as a user connects instead of after the next sync.
        Return True if the connector manifest has changed and should be
        re-registered.
        """
        adapter = self.mcp_adapter
        if adapter is None:
            return False
        credentials = dict(request.credentials)
        credentials["_omni_source_id"] = request.source_id
        await self.bootstrap_mcp(credentials)
        return adapter._has_cached_catalog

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
            source_type_aliases=self.source_type_aliases,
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

    def _mcp_auth_required_response(
        self,
        credentials: Mapping[str, Any],
        message: str,
        *,
        source_id: str | None = None,
        source_type: str | None = None,
        auth: Mapping[str, Any] | None = None,
    ) -> JSONResponse | None:
        """Build the standard 412 ``needs_user_auth`` response for a terminal
        MCP authentication failure, or None for any other failure."""
        status_file = None
        if auth:
            env = auth.get("env")
            if isinstance(env, dict):
                status_file = env.get(MCP_AUTH_STATUS_FILE_ENV)
        marker_auth = False
        if isinstance(status_file, str) and status_file:
            try:
                with open(status_file, encoding="utf-8") as marker:
                    marker_auth = marker.read().strip() == "needs_user_auth"
                # The marker is a short-lived per-attempt temp file; consume
                # it after reading so failed authentications do not accumulate
                # in the connector container.
                os.unlink(status_file)
            except OSError:
                pass
        if message == MCP_AUTH_REQUIRED_MESSAGE:
            marker_auth = True
        if not self.mcp_authentication_error(message) and not marker_auth:
            return None
        resolved_source_id = source_id or credentials.get("source_id")
        resolved_source_type = source_type or (
            self.source_types[0] if self.source_types else None
        )
        if not isinstance(resolved_source_id, str) or not resolved_source_id:
            return None
        if not isinstance(resolved_source_type, str) or not resolved_source_type:
            return None
        oauth_config = self.oauth_config()
        provider = oauth_config.provider if oauth_config is not None else None
        return JSONResponse(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            content={
                "error": "needs_user_auth",
                "source_id": resolved_source_id,
                "source_type": resolved_source_type,
                "provider": provider,
                "oauth_start_url": f"/api/oauth/start?source_id={resolved_source_id}",
            },
        )

    async def execute_mcp_action(
        self,
        action: str,
        params: Mapping[str, Any],
        credentials: dict[str, Any],
        source: Source | None = None,
    ) -> Response | None:
        """Dispatch an action to the MCP server.

        Returns None when the action is not MCP-dispatchable (no MCP server,
        or a native action name, which always wins). Every other name gets a
        response here: an MCP failure must never fall through to a native
        action with different authorization semantics.
        """
        adapter = self.mcp_adapter_for_source(source)
        native_action_names = {definition.name for definition in self.actions}
        if adapter is None or action in native_action_names:
            return None
        if not self.mcp_action_allowed(action, source):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"error": "MCP action is disabled by source policy"},
            )
        try:
            mcp_action_names = await self.mcp_action_names_for_source(source)
        except Exception:
            logger.warning("Failed to identify MCP action", exc_info=True)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"error": "MCP catalog is unavailable"},
            )
        if action not in mcp_action_names:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={"error": "Action is not in the connector catalog"},
            )
        try:
            self.validate_mcp_action(action, dict(params), source)
        except ValueError as e:
            logger.info("MCP action %s refused by connector validation: %s", action, e)
            return ActionResponse.failure(str(e)).to_response(
                status_code=status.HTTP_400_BAD_REQUEST
            )

        source_id = source.id if source else None
        source_type = source.source_type if source else None
        auth: dict[str, Any] = {}
        try:
            auth = self._prepare_mcp_auth(credentials)
            arguments = self.prepare_mcp_tool_arguments(action, params)
            response = await adapter.execute_tool(action, arguments, **auth)
            if response.status != "success" and response.error:
                auth_response = self._mcp_auth_required_response(
                    credentials,
                    response.error,
                    source_id=source_id,
                    source_type=source_type,
                    auth=auth,
                )
                if auth_response is not None:
                    return auth_response
            status_code = (
                status.HTTP_200_OK
                if response.status == "success"
                else status.HTTP_400_BAD_REQUEST
            )
            return JSONResponse(content=response.model_dump(), status_code=status_code)
        except Exception as e:
            auth_response = self._mcp_auth_required_response(
                credentials,
                str(e),
                source_id=source_id,
                source_type=source_type,
                auth=auth,
            )
            if auth_response is not None:
                return auth_response
            logger.warning("MCP action execution failed", exc_info=True)
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content={"error": "MCP action execution failed"},
            )

    async def execute_action(
        self,
        action: str,
        params: dict[str, Any],
        credentials: dict[str, Any],
        source: Source | None = None,
        actor_email: str | None = None,
    ) -> Response:
        """Execute an action.

        Override in connectors with native actions, and call ``super()`` for
        names you don't handle so MCP tools keep working.
        """
        response = await self.execute_mcp_action(action, params, credentials, source)
        if response is not None:
            return response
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
