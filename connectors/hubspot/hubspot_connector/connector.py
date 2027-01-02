"""Main HubSpotConnector class."""

import logging
import time
from typing import Any

from omni_connector import (
    Connector,
    Document,
    HttpMcpServer,
    McpToolPolicy,
    OAuthManifestConfig,
    OAuthScopeSet,
    SearchOperator,
    SyncContext,
    SyncMode,
)

from .access import HubSpotAccess, super_admins_group
from .checkpoint import HubSpotCheckpoint
from .client import (
    AuthenticationError,
    ForbiddenError,
    HubSpotAccount,
    HubSpotClient,
    HubSpotError,
)
from .config import (
    HUBSPOT_MCP_TOOLS,
    HUBSPOT_MCP_URL,
    HUBSPOT_OBJECT_TYPES,
    SEARCH_LAG_MS,
    TYPES_WITHOUT_DELETED_LIST,
)
from .mappers import generate_content, map_hubspot_object_to_document
from .pagination import paginate_all, paginate_archived, paginate_modified

logger = logging.getLogger(__name__)


class HubSpotConnector(Connector):
    """HubSpot CRM connector for Omni."""

    @property
    def name(self) -> str:
        return "hubspot"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def source_types(self) -> list[str]:
        return ["hubspot"]

    @property
    def display_name(self) -> str:
        return "HubSpot"

    @property
    def description(self) -> str:
        return "Connect to HubSpot CRM contacts, companies, deals, and more"

    @property
    def sync_modes(self) -> list[str]:
        return ["full", "incremental"]

    @property
    def mcp_server(self) -> HttpMcpServer:
        return HttpMcpServer(url=HUBSPOT_MCP_URL)

    @property
    def mcp_tool_policy(self) -> McpToolPolicy:
        # Reading must not depend on how HubSpot annotates its tools.
        return McpToolPolicy(
            allowed_tools=HUBSPOT_MCP_TOOLS,
            mode_overrides={
                name: "read" for name in HUBSPOT_MCP_TOOLS - {"manage_crm_objects"}
            },
        )

    def mcp_authentication_error(self, message: str) -> bool:
        # A match deletes the user's sign-in, and tool errors quote record IDs, so
        # only the HTTP status line counts.
        return "401 unauthorized" in message.lower()

    def oauth_config(self) -> OAuthManifestConfig:
        # The admin creates an MCP connector in HubSpot and enters its client
        # here. HubSpot gives each person the scopes their own account allows.
        return OAuthManifestConfig(
            provider="hubspot",
            auth_endpoint=f"{HUBSPOT_MCP_URL}/oauth/authorize/user",
            token_endpoint=f"{HUBSPOT_MCP_URL}/oauth/v3/token",
            scopes={"hubspot": OAuthScopeSet(read=[], write=[])},
            pkce_required=True,
            token_endpoint_auth_method="client_secret_post",
            supports_org_oauth=False,
        )

    async def bootstrap_mcp(self, credentials: dict[str, Any]) -> None:
        # Syncs pass the service key, which the MCP server refuses.
        if (
            credentials.get("credentials", credentials)
            .get("access_token", "")
            .startswith("pat-")
        ):
            return
        await super().bootstrap_mcp(credentials)

    def prepare_mcp_headers(self, credentials: dict[str, Any]) -> dict[str, str]:
        token = credentials.get("credentials", credentials).get("access_token")
        # The sync's service key can't be used with the MCP server, and must
        # never be used to act for a person.
        if not token or token.startswith("pat-"):
            raise ValueError("Missing HubSpot OAuth access token for MCP")
        return {"Authorization": f"Bearer {token}"}

    @property
    def search_operators(self) -> list[SearchOperator]:
        return [
            SearchOperator(
                operator="owner", attribute_key="owner_email", value_type="person"
            ),
            SearchOperator(operator="stage", attribute_key="stage", value_type="text"),
            SearchOperator(
                operator="priority", attribute_key="priority", value_type="text"
            ),
            SearchOperator(
                operator="status", attribute_key="status", value_type="text"
            ),
        ]

    async def sync(
        self,
        source_config: dict[str, Any],
        credentials: dict[str, Any],
        checkpoint: dict[str, Any] | None,
        ctx: SyncContext,
    ) -> None:
        """
        Sync all HubSpot CRM objects, or those changed since the last sync.

        Args:
            source_config: Source configuration (may contain portal_id)
            credentials: Must contain 'access_token'
            checkpoint: Where the last successful sync got to
            ctx: Sync context with emit(), complete(), etc.
        """
        access_token = credentials.get("access_token")
        if not access_token:
            await ctx.fail("Missing access_token in credentials")
            return

        api_url = source_config.get("api_url")

        client = HubSpotClient(access_token=access_token, base_url=api_url)

        # Test connection first
        try:
            await client.test_connection()
        except AuthenticationError as e:
            await ctx.fail(f"Authentication failed: {e}")
            return
        except HubSpotError as e:
            await ctx.fail(f"Connection test failed: {e}")
            return

        try:
            account = await client.get_account()
            logger.info("Starting HubSpot sync for portal %s", account.portal_id)
            access = await self._read_access(client, ctx)

            progress = HubSpotCheckpoint.resume(
                checkpoint if ctx.sync_mode == SyncMode.INCREMENTAL else None,
                access.owners_digest(),
            )
            next_cursor = int(time.time() * 1000) - SEARCH_LAG_MS

            # Sync each object type sequentially
            for object_type in HUBSPOT_OBJECT_TYPES:
                if ctx.is_cancelled():
                    await ctx.fail("Cancelled by user")
                    return

                since = progress.cursors.get(object_type)
                if await self._sync_object_type(
                    client, object_type, since, account, access, ctx
                ):
                    progress.cursors[object_type] = next_cursor

            if ctx.is_cancelled():
                await ctx.fail("Cancelled by user")
                return

            await ctx.complete(checkpoint=progress.to_json())
            logger.info(
                "Sync completed: %d scanned, %d emitted",
                ctx.documents_scanned,
                ctx.documents_emitted,
            )
        except AuthenticationError as e:
            logger.error("Authentication error during sync: %s", e)
            await ctx.fail(f"Authentication failed: {e}")
        except Exception as e:
            logger.exception("Sync failed with unexpected error")
            await ctx.fail(str(e))

    async def _read_access(
        self, client: HubSpotClient, ctx: SyncContext
    ) -> HubSpotAccess:
        try:
            access = await client.get_access(super_admins_group(ctx.source_id))
        except ForbiddenError as e:
            raise HubSpotError(
                "Can't read the HubSpot owners and users, who decide who can find a "
                "record. The service key needs the scopes crm.objects.owners.read, "
                f"crm.objects.users.read and settings.users.read. {e}"
            ) from e
        if not access.super_admin_emails:
            raise HubSpotError("HubSpot returned no active super admins")

        await ctx.emit_group_membership(
            group_email=access.super_admins_group,
            group_name="HubSpot super admins",
            member_emails=access.super_admin_emails,
        )
        return access

    async def _sync_object_type(
        self,
        client: HubSpotClient,
        object_type: str,
        since_ms: int | None,
        account: HubSpotAccount,
        access: HubSpotAccess,
        ctx: SyncContext,
    ) -> bool:
        """
        Sync the objects of one type and remove the deleted ones.

        Args:
            client: HubSpot API client
            object_type: Type of object to sync
            since_ms: Only sync objects modified since then
            account: The HubSpot account, for URL generation
            access: Who can view records
            ctx: Sync context

        Returns:
            Whether everything was synced
        """
        logger.info("Syncing %s objects", object_type)
        count = 0
        complete = True
        objects = (
            paginate_all(client, object_type)
            if since_ms is None
            else paginate_modified(client, object_type, since_ms)
        )

        try:
            async for obj in objects:
                if ctx.is_cancelled():
                    logger.info("Sync cancelled during %s sync", object_type)
                    return False

                await ctx.increment_scanned()
                count += 1

                try:
                    doc = await self._process_object(
                        object_type, obj, account, access, ctx
                    )
                    if doc:
                        await ctx.emit(doc)
                except Exception as e:
                    external_id = f"{object_type}:{obj.get('id', 'unknown')}"
                    logger.warning("Error processing %s: %s", external_id, e)
                    await ctx.emit_error(external_id, str(e))
                    complete = False

            if object_type not in TYPES_WITHOUT_DELETED_LIST:
                await self._remove_deleted(client, object_type, since_ms, ctx)
        except AuthenticationError:
            raise
        except HubSpotError as e:
            logger.error("Error fetching %s objects: %s", object_type, e)
            # Report the failure so user knows this object type was skipped
            await ctx.emit_error(
                f"{object_type}:*",
                f"Failed to fetch {object_type}: {e}",
            )
            complete = False

        logger.info("Finished syncing %s: %d objects processed", object_type, count)
        return complete

    async def _remove_deleted(
        self,
        client: HubSpotClient,
        object_type: str,
        since_ms: int | None,
        ctx: SyncContext,
    ) -> None:
        async for obj in paginate_archived(client, object_type):
            deleted_at = obj["archived_at"]
            if since_ms is None or deleted_at.timestamp() * 1000 >= since_ms:
                await ctx.emit_deleted(f"{object_type}:{obj['id']}")

    async def _process_object(
        self,
        object_type: str,
        obj: dict[str, Any],
        account: HubSpotAccount,
        access: HubSpotAccess,
        ctx: SyncContext,
    ) -> Document:
        """
        Process a single HubSpot object into a Document.

        Args:
            object_type: Type of object
            obj: HubSpot object data
            account: The HubSpot account
            access: Who can view records
            ctx: Sync context

        Returns:
            Document instance or None if processing fails
        """
        # Generate content from object properties
        content = generate_content(object_type, obj)
        content_id = await ctx.content_storage.save(content, "text/plain")
        owner_id = obj["properties"].get("hubspot_owner_id")

        return map_hubspot_object_to_document(
            object_type=object_type,
            obj=obj,
            content_id=content_id,
            permissions=access.permissions(owner_id),
            owner_email=access.owner_email(owner_id),
            account=account,
        )
