"""Main ClickUpConnector class."""

import logging
import time
from dataclasses import dataclass
from typing import Mapping

from omni_connector import (
    ActionDefinition,
    ActionResponse,
    Connector,
    DocumentPermissions,
    HttpMcpServer,
    OAuthManifestConfig,
    OAuthScopeSet,
    SearchOperator,
    Source,
    SourceTypeAliases,
    SyncContext,
    SyncMode,
)

from .access import (
    AccessReader,
    SentState,
    TaskGroups,
    fingerprint,
    remove_docs,
    send_group,
)
from .client import (
    AuthenticationError,
    ClickUpClient,
    ClickUpError,
    NotAuthorizedError,
    NotFoundError,
)
from .config import (
    CHECKPOINT_INTERVAL,
    CLOCK_TOLERANCE_MS,
    CLICKUP_MCP_URL,
    CLICKUP_OAUTH_AUTH_ENDPOINT,
    CLICKUP_OAUTH_REGISTRATION_ENDPOINT,
    CLICKUP_OAUTH_RESOURCE,
    CLICKUP_OAUTH_SCOPES,
    CLICKUP_OAUTH_TOKEN_ENDPOINT,
    READ_ALL_TASKS_INTERVAL_MS,
    TASKS_PER_PAGE,
)
from .mappers import (
    HierarchyLookup,
    generate_doc_content,
    generate_task_content,
    map_doc_to_document,
    map_task_to_document,
)
from .models import (
    ClickUpApiDoc,
    ClickUpApiTask,
    ClickUpSourceConfig,
    ClickUpSyncCheckpoint,
    WorkspaceProgress,
    WorkspaceSyncPhase,
    WorkspaceSyncState,
    parse_space,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkspaceTaskSyncResult:
    checkpoint: ClickUpSyncCheckpoint
    latest_task_updated_ts: int
    emitted_since_checkpoint: int
    tasks_read_at: int | None


@dataclass(frozen=True)
class WorkspaceDocSyncResult:
    checkpoint: ClickUpSyncCheckpoint
    latest_doc_updated_ts: int
    emitted_since_checkpoint: int


def _timestamp_ms(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, str):
        try:
            return max(int(value), 0)
        except ValueError:
            return 0
    return 0


class ClickUpConnector(Connector):
    """ClickUp connector for Omni."""

    @property
    def name(self) -> str:
        return "clickup"

    @property
    def display_name(self) -> str:
        return "ClickUp"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def source_types(self) -> list[str]:
        return ["clickup"]

    @property
    def source_type_aliases(self) -> list[SourceTypeAliases]:
        return [
            SourceTypeAliases(source_type="clickup", aliases=["click_up"]),
        ]

    @property
    def description(self) -> str:
        return "Connect to ClickUp tasks and docs"

    @property
    def sync_modes(self) -> list[str]:
        return ["full", "incremental"]

    @property
    def mcp_server(self) -> HttpMcpServer:
        return HttpMcpServer(url=CLICKUP_MCP_URL)

    @property
    def actions(self) -> list[ActionDefinition]:
        return [
            ActionDefinition(
                name="search_spaces",
                description="Search ClickUp spaces available to this source",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Optional search query to filter spaces by name or ID",
                        }
                    },
                },
                mode="read",
                source_types=["clickup"],
                admin_only=True,
            ),
            ActionDefinition(
                name="validate_credentials",
                description="Check that the ClickUp API token works",
                mode="read",
                credential_scope="org",
                source_types=["clickup"],
                admin_only=True,
                hidden=True,
            ),
        ]

    @property
    def search_operators(self) -> list[SearchOperator]:
        return [
            SearchOperator(
                operator="status", attribute_key="status", value_type="text"
            ),
            SearchOperator(
                operator="priority", attribute_key="priority", value_type="text"
            ),
            SearchOperator(
                operator="assignee", attribute_key="assignee", value_type="person"
            ),
            SearchOperator(operator="tag", attribute_key="tags", value_type="text"),
            SearchOperator(
                operator="space", attribute_key="space_name", value_type="text"
            ),
            SearchOperator(
                operator="list", attribute_key="list_name", value_type="text"
            ),
        ]

    def oauth_config(self) -> OAuthManifestConfig | None:
        return OAuthManifestConfig(
            provider="clickup",
            auth_endpoint=CLICKUP_OAUTH_AUTH_ENDPOINT,
            token_endpoint=CLICKUP_OAUTH_TOKEN_ENDPOINT,
            userinfo_email_field="user.email",
            identity_scopes=[],
            scopes={
                "clickup": OAuthScopeSet(
                    read=[CLICKUP_OAUTH_SCOPES[0]],
                    write=CLICKUP_OAUTH_SCOPES,
                )
            },
            extra_auth_params={"resource": CLICKUP_OAUTH_RESOURCE},
            scope_separator=" ",
            registration_endpoint=CLICKUP_OAUTH_REGISTRATION_ENDPOINT,
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
            resource=CLICKUP_OAUTH_RESOURCE,
        )

    def _extract_credentials_blob(
        self, credentials: Mapping[str, object]
    ) -> Mapping[str, object]:
        raw = credentials.get("credentials", credentials)
        if isinstance(raw, Mapping):
            return raw
        return {}

    def _mcp_access_token(self, credentials: Mapping[str, object]) -> str | None:
        raw = self._extract_credentials_blob(credentials)
        token = raw.get("access_token")
        if isinstance(token, str) and token:
            return token
        return None

    def prepare_mcp_headers(self, credentials: Mapping[str, object]) -> dict[str, str]:
        token = self._mcp_access_token(credentials)
        if not token:
            raise ValueError("Missing ClickUp OAuth access_token for MCP")
        return {"Authorization": f"Bearer {token}"}

    def _rest_api_token(self, credentials: Mapping[str, object]) -> str | None:
        raw = self._extract_credentials_blob(credentials)
        token = raw.get("token") or raw.get("access_token")
        if isinstance(token, str) and token:
            return token
        return None

    async def bootstrap_mcp(self, credentials: Mapping[str, object]) -> None:
        if not self._mcp_access_token(credentials):
            logger.warning(
                "Skipping ClickUp MCP bootstrap: no OAuth access_token present in credential payload"
            )
            return
        logger.info(
            "Bootstrapping ClickUp MCP catalog with authenticated OAuth credentials"
        )
        await super().bootstrap_mcp(dict(credentials))

    async def execute_action(
        self,
        action: str,
        params: Mapping[str, object],
        credentials: Mapping[str, object],
        source: Source | None = None,
        actor_email: str | None = None,
    ):
        if action == "search_spaces":
            return await self._search_spaces(params, credentials, source)
        if action == "validate_credentials":
            return await self._validate_credentials(credentials, source)
        return await super().execute_action(
            action,
            dict(params),
            dict(credentials),
            source=source,
            actor_email=actor_email,
        )

    async def _validate_credentials(
        self, credentials: Mapping[str, object], source: Source | None
    ):
        token = self._rest_api_token(credentials)
        if not token:
            return ActionResponse.failure("Missing ClickUp token").to_response(
                status_code=400
            )

        api_url = (
            ClickUpSourceConfig.from_mapping(source.config).api_url if source else None
        )
        client = ClickUpClient(token=token, base_url=api_url)
        try:
            authenticated = bool(await client.get_workspaces())
        except AuthenticationError:
            authenticated = False
        except ClickUpError as e:
            return ActionResponse.failure(
                f"Failed to check the ClickUp token: {e}"
            ).to_response(status_code=502)
        finally:
            await client.close()

        return ActionResponse.success({"authenticated": authenticated}).to_response()

    async def _search_spaces(
        self,
        params: Mapping[str, object],
        credentials: Mapping[str, object],
        source: Source | None,
    ):
        token = self._rest_api_token(credentials)
        if not token:
            return ActionResponse.failure(
                "Missing ClickUp token for searching spaces"
            ).to_response(status_code=400)

        query = str(params.get("query") or "").strip().lower()
        # The token goes to this address, so it never comes from the caller's params.
        api_url = (
            ClickUpSourceConfig.from_mapping(source.config).api_url if source else None
        )
        client = ClickUpClient(token=token, base_url=api_url)
        spaces: list[dict[str, str]] = []

        try:
            workspaces = await client.get_workspaces()
            for workspace in workspaces:
                team_id = str(workspace["id"])
                team_name = str(workspace.get("name") or team_id)
                for space in await client.list_spaces(team_id):
                    space_id = str(space.get("id", ""))
                    space_name = str(space.get("name", ""))
                    if (
                        query
                        and query not in space_id.lower()
                        and query not in space_name.lower()
                        and query not in team_name.lower()
                    ):
                        continue
                    spaces.append(
                        {
                            "id": space_id,
                            "name": space_name,
                            "workspace_id": team_id,
                            "workspace_name": team_name,
                        }
                    )
        except AuthenticationError as e:
            return ActionResponse.failure(f"Authentication failed: {e}").to_response(
                status_code=401
            )
        except ClickUpError as e:
            return ActionResponse.failure(
                f"Failed to search ClickUp spaces: {e}"
            ).to_response(status_code=502)
        finally:
            await client.close()

        return ActionResponse.success({"spaces": spaces}).to_response()

    async def sync(
        self,
        source_config: Mapping[str, object],
        credentials: Mapping[str, object],
        checkpoint: Mapping[str, object] | None,
        ctx: SyncContext,
    ) -> None:
        token = credentials.get("token")
        if not isinstance(token, str) or not token:
            await ctx.fail("Missing 'token' in credentials")
            return

        config = ClickUpSourceConfig.from_mapping(source_config)
        sync_checkpoint = ClickUpSyncCheckpoint.from_mapping(checkpoint).for_mode(
            ctx.sync_mode.value,
            is_resume=ctx.is_resume,
        )
        emitted_since_checkpoint = 0
        client = ClickUpClient(token=token, base_url=config.api_url)

        try:
            workspaces = await client.get_workspaces()
        except AuthenticationError as e:
            await ctx.fail(f"Authentication failed: {e}")
            return
        except ClickUpError as e:
            await ctx.fail(f"Connection test failed: {e}")
            return

        if not workspaces:
            await ctx.fail("No workspaces found for the provided token")
            return

        logger.info(
            "Starting ClickUp %s sync across %d workspace(s)",
            ctx.sync_mode.value,
            len(workspaces),
        )
        if config.space_filters:
            logger.info(
                "ClickUp sync limited to %d selected space(s)",
                len(config.space_filters),
            )

        try:
            # Persist a run-scoped checkpoint immediately. This prevents a resumed
            # full sync from falling back to the source's previous completed
            # incremental checkpoint if the connector dies before the first page.
            await ctx.save_checkpoint(sync_checkpoint.to_json())

            indexed_docs = SentState(ctx, "indexed_docs")
            task_groups = SentState(ctx, "task_groups")
            unsent_tasks = SentState(ctx, "unsent_tasks")
            indexed_tasks = SentState(ctx, "indexed_tasks")
            emptied_groups = SentState(ctx, "emptied_groups")
            token_owner_email = (
                await client.get_token_owner_email() if config.include_docs else None
            )

            for workspace in workspaces:
                if ctx.is_cancelled():
                    await ctx.fail("Cancelled by user")
                    return

                team_id = str(workspace["id"])
                team_name = workspace.get("name", team_id)
                base_state = sync_checkpoint.workspaces.get(
                    team_id, WorkspaceSyncState()
                )

                logger.info("Syncing workspace '%s' (id=%s)", team_name, team_id)

                # Build hierarchy lookup for space/folder/list names.
                hierarchy = await self._build_hierarchy(client, team_id)

                # Sync group memberships before documents.
                reader = AccessReader(client, workspace)
                if not emptied_groups.is_current(team_id, "old", "empty"):
                    await emptied_groups.prepare(team_id, ["old"])
                    await self._empty_old_groups(ctx, team_id, hierarchy)
                    emptied_groups.sent(team_id, "old", "empty")
                groups = TaskGroups(ctx, task_groups, reader)
                await groups.refresh(hierarchy.list_ids(config.space_filters))
                if ctx.is_cancelled():
                    await ctx.fail("Cancelled by user")
                    return

                task_result = await self._sync_workspace_tasks(
                    client=client,
                    team_id=team_id,
                    hierarchy=hierarchy,
                    allowed_space_ids=config.space_filters,
                    base_state=base_state,
                    checkpoint=sync_checkpoint,
                    groups=groups,
                    unsent_tasks=unsent_tasks,
                    indexed_tasks=indexed_tasks,
                    ctx=ctx,
                    emitted_since_checkpoint=emitted_since_checkpoint,
                )
                sync_checkpoint = task_result.checkpoint
                emitted_since_checkpoint = task_result.emitted_since_checkpoint
                if ctx.is_cancelled():
                    return

                if token_owner_email is not None:
                    doc_result = await self._sync_workspace_docs(
                        client=client,
                        team_id=team_id,
                        hierarchy=hierarchy,
                        allowed_space_ids=config.space_filters,
                        base_state=base_state,
                        checkpoint=sync_checkpoint,
                        latest_task_updated_ts=task_result.latest_task_updated_ts,
                        tasks_read_at=task_result.tasks_read_at,
                        reader=reader,
                        token_owner_email=token_owner_email,
                        indexed_docs=indexed_docs,
                        # ClickUp doesn't change a doc's `date_updated` when a
                        # page is edited, so read all docs when all tasks are.
                        read_all=task_result.tasks_read_at != base_state.tasks_read_at,
                        ctx=ctx,
                        emitted_since_checkpoint=emitted_since_checkpoint,
                    )
                    sync_checkpoint = doc_result.checkpoint
                    emitted_since_checkpoint = doc_result.emitted_since_checkpoint
                    latest_doc_updated_ts = doc_result.latest_doc_updated_ts
                    if ctx.is_cancelled():
                        return
                else:
                    await remove_docs(ctx, indexed_docs, team_id, set())
                    latest_doc_updated_ts = base_state.last_doc_updated_ts

                completed_state = base_state.completed(
                    latest_task_updated_ts=task_result.latest_task_updated_ts,
                    latest_doc_updated_ts=latest_doc_updated_ts,
                    tasks_read_at=task_result.tasks_read_at,
                )
                sync_checkpoint = sync_checkpoint.with_workspace(
                    team_id, completed_state
                )
                await ctx.save_checkpoint(sync_checkpoint.to_json())
                emitted_since_checkpoint = 0

            team_ids = {str(workspace["id"]) for workspace in workspaces}
            for team_id in sorted(indexed_docs.teams() - team_ids):
                await remove_docs(ctx, indexed_docs, team_id, set())
            for team_id in sorted(task_groups.teams() - team_ids):
                for key in sorted(task_groups.keys(team_id)):
                    await send_group(ctx, task_groups, team_id, key, None)
            for team_id in sorted(indexed_tasks.teams() - team_ids):
                for task_id in sorted(indexed_tasks.keys(team_id)):
                    await ctx.emit_deleted(f"clickup:task:{task_id}")
                    indexed_tasks.sent(team_id, task_id, None)
            for team_id in sorted(unsent_tasks.teams() - team_ids):
                for task_id in unsent_tasks.keys(team_id):
                    unsent_tasks.sent(team_id, task_id, None)
            await ctx.complete(checkpoint=sync_checkpoint.to_json())
            for state in (
                indexed_docs,
                task_groups,
                unsent_tasks,
                indexed_tasks,
                emptied_groups,
            ):
                await state.confirm()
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
        finally:
            await client.close()

    async def _empty_old_groups(
        self, ctx: SyncContext, team_id: str, hierarchy: HierarchyLookup
    ) -> None:
        """Empty the workspace and space groups used by earlier releases. Their
        documents move to the new groups as this sync sends them."""
        groups = [f"clickup:workspace:{team_id}"]
        groups += [f"clickup:space:{space_id}" for space_id in hierarchy.space_ids()]
        for group in groups:
            await ctx.emit_group_membership(
                group_email=group, member_emails=[], group_name=group
            )

    async def _sync_workspace_tasks(
        self,
        *,
        client: ClickUpClient,
        team_id: str,
        hierarchy: HierarchyLookup,
        allowed_space_ids: set[str],
        base_state: WorkspaceSyncState,
        checkpoint: ClickUpSyncCheckpoint,
        groups: TaskGroups,
        unsent_tasks: SentState,
        indexed_tasks: SentState,
        ctx: SyncContext,
        emitted_since_checkpoint: int,
    ) -> WorkspaceTaskSyncResult:
        progress = base_state.in_progress
        if progress is not None and progress.phase in {
            WorkspaceSyncPhase.DOCS,
            WorkspaceSyncPhase.COMPLETE,
        }:
            return WorkspaceTaskSyncResult(
                checkpoint=checkpoint,
                latest_task_updated_ts=progress.latest_task_updated_ts,
                emitted_since_checkpoint=emitted_since_checkpoint,
                tasks_read_at=progress.tasks_read_at,
            )

        resume_tasks = (
            progress is not None and progress.phase == WorkspaceSyncPhase.TASKS
        )
        page = progress.task_page if resume_tasks else 0
        start_offset = progress.task_offset if resume_tasks else 0
        latest_task_updated_ts = (
            progress.latest_task_updated_ts
            if resume_tasks
            else base_state.last_task_updated_ts
        )
        now = int(time.time() * 1000)
        last_read_at = base_state.tasks_read_at
        if resume_tasks:
            tasks_read_at = progress.tasks_read_at
        elif (
            ctx.sync_mode == SyncMode.INCREMENTAL
            and last_read_at is not None
            and now - last_read_at < READ_ALL_TASKS_INTERVAL_MS
        ):
            tasks_read_at = last_read_at
        else:
            tasks_read_at = now
        read_all = tasks_read_at is None or tasks_read_at != last_read_at
        date_updated_gt = None if read_all else base_state.last_task_updated_ts

        # A task can change after it was read, so the next sync has to look again
        # for what changed since this one began.
        if not resume_tasks:
            latest_allowed_ts = now - CLOCK_TOLERANCE_MS
        elif read_all and tasks_read_at is not None:
            latest_allowed_ts = tasks_read_at - CLOCK_TOLERANCE_MS
        else:
            latest_allowed_ts = progress.latest_task_updated_ts

        async def reread(task_ids: set[str]) -> None:
            for task_id in sorted(task_ids):
                if ctx.is_cancelled():
                    return
                await ctx.heartbeat()
                try:
                    task = await self._find_task(
                        client, task_id, hierarchy, allowed_space_ids
                    )
                    if task is None:
                        await ctx.emit_deleted(f"clickup:task:{task_id}")
                        if task_id in indexed_tasks.keys(team_id):
                            indexed_tasks.sent(team_id, task_id, None)
                    else:
                        await indexed_tasks.prepare(team_id, [task_id])
                        await self._send_task(client, task, hierarchy, groups, ctx)
                    if task_id in unsent_tasks.keys(team_id):
                        unsent_tasks.sent(team_id, task_id, None)
                except AuthenticationError:
                    raise
                except Exception as e:
                    await ctx.emit_error(f"clickup:task:{task_id}", str(e))
                    await unsent_tasks.prepare(team_id, [task_id])

        await reread(unsent_tasks.keys(team_id))
        listed: set[str] = set()

        while True:
            tasks = await client.list_tasks_page(
                team_id, page, date_updated_gt=date_updated_gt
            )
            if not tasks:
                break
            to_send = [
                task["id"]
                for task in tasks
                if not allowed_space_ids
                or self._task_in_allowed_space(task, hierarchy, allowed_space_ids)
            ]
            listed.update(to_send)
            await indexed_tasks.prepare(team_id, to_send)

            offset = (
                start_offset
                if page == (progress.task_page if resume_tasks else 0)
                else 0
            )
            for index in range(offset, len(tasks)):
                if ctx.is_cancelled():
                    await ctx.fail("Cancelled by user")
                    return WorkspaceTaskSyncResult(
                        checkpoint=checkpoint,
                        latest_task_updated_ts=latest_task_updated_ts,
                        emitted_since_checkpoint=emitted_since_checkpoint,
                        tasks_read_at=tasks_read_at,
                    )

                task = tasks[index]
                if task["id"] not in listed:
                    continue

                await ctx.increment_scanned()
                try:
                    await self._send_task(client, task, hierarchy, groups, ctx)
                    emitted_since_checkpoint += 1

                    latest_task_updated_ts = max(
                        latest_task_updated_ts,
                        min(_timestamp_ms(task.get("date_updated")), latest_allowed_ts),
                    )
                    if emitted_since_checkpoint >= CHECKPOINT_INTERVAL:
                        checkpoint = await self._save_workspace_progress(
                            ctx=ctx,
                            checkpoint=checkpoint,
                            team_id=team_id,
                            base_state=base_state,
                            progress=WorkspaceProgress(
                                phase=WorkspaceSyncPhase.TASKS,
                                task_page=page,
                                task_offset=index + 1,
                                latest_task_updated_ts=latest_task_updated_ts,
                                latest_doc_updated_ts=base_state.last_doc_updated_ts,
                                tasks_read_at=tasks_read_at,
                            ),
                        )
                        emitted_since_checkpoint = 0
                except AuthenticationError:
                    raise
                except Exception as e:
                    eid = f"clickup:task:{task.get('id', '?')}"
                    logger.warning("Error processing %s: %s", eid, e)
                    await ctx.emit_error(eid, str(e))
                    # The next sync tries again, also if the task doesn't change.
                    await unsent_tasks.prepare(team_id, [task["id"]])

            next_page = page + 1
            checkpoint = await self._save_workspace_progress(
                ctx=ctx,
                checkpoint=checkpoint,
                team_id=team_id,
                base_state=base_state,
                progress=WorkspaceProgress(
                    phase=WorkspaceSyncPhase.TASKS,
                    task_page=next_page,
                    task_offset=0,
                    latest_task_updated_ts=latest_task_updated_ts,
                    latest_doc_updated_ts=base_state.last_doc_updated_ts,
                    tasks_read_at=tasks_read_at,
                ),
            )
            emitted_since_checkpoint = 0
            if len(tasks) < TASKS_PER_PAGE:
                break
            page = next_page
            start_offset = 0

        # A resumed sync didn't list the tasks before its checkpoint, so it can't
        # tell which are gone. The next sync has to read all tasks again.
        if read_all:
            if resume_tasks:
                tasks_read_at = last_read_at
            else:
                await reread(indexed_tasks.keys(team_id) - listed)

        return WorkspaceTaskSyncResult(
            checkpoint=checkpoint,
            latest_task_updated_ts=latest_task_updated_ts,
            emitted_since_checkpoint=emitted_since_checkpoint,
            tasks_read_at=tasks_read_at,
        )

    async def _find_task(
        self,
        client: ClickUpClient,
        task_id: str,
        hierarchy: HierarchyLookup,
        allowed_space_ids: set[str],
    ) -> ClickUpApiTask | None:
        """Return the task, or None if it's gone the token's owner can't open
        it, or its space isn't synced."""
        try:
            task = await client.get_task(task_id)
        except (NotFoundError, NotAuthorizedError):
            return None
        if allowed_space_ids and not self._task_in_allowed_space(
            task, hierarchy, allowed_space_ids
        ):
            return None
        return task

    async def _send_task(
        self,
        client: ClickUpClient,
        task: ClickUpApiTask,
        hierarchy: HierarchyLookup,
        groups: TaskGroups,
        ctx: SyncContext,
    ) -> None:
        own_access = await client.has_own_access(groups.team_id, task)
        try:
            group = await groups.group_for(task, own_access)
            comments = await client.get_task_comments(task["id"])
            content = generate_task_content(task, comments, hierarchy)
            content_id = await ctx.content_storage.save(content, "text/plain")
            await ctx.emit(
                map_task_to_document(task, comments, content_id, group, hierarchy)
            )
        except Exception:
            # The task may have moved or changed access since it was indexed, so the
            # old copy can't stay until the task can be sent again.
            await ctx.emit_deleted(f"clickup:task:{task['id']}")
            raise

    async def _sync_workspace_docs(
        self,
        *,
        client: ClickUpClient,
        team_id: str,
        hierarchy: HierarchyLookup,
        allowed_space_ids: set[str],
        base_state: WorkspaceSyncState,
        checkpoint: ClickUpSyncCheckpoint,
        tasks_read_at: int | None,
        latest_task_updated_ts: int,
        reader: AccessReader,
        token_owner_email: str,
        indexed_docs: SentState,
        read_all: bool,
        ctx: SyncContext,
        emitted_since_checkpoint: int,
    ) -> WorkspaceDocSyncResult:
        progress = base_state.in_progress
        resume_docs = progress is not None and progress.phase == WorkspaceSyncPhase.DOCS
        cursor = progress.doc_cursor if resume_docs else None
        start_offset = progress.doc_offset if resume_docs else 0
        latest_doc_updated_ts = (
            progress.latest_doc_updated_ts
            if resume_docs
            else base_state.last_doc_updated_ts
        )
        date_updated_gt = (
            base_state.last_doc_updated_ts
            if ctx.sync_mode == SyncMode.INCREMENTAL and not read_all
            else None
        )

        # A doc can change while the sync runs, after it was listed.
        latest_allowed_ts = int(time.time() * 1000) - CLOCK_TOLERANCE_MS
        listed: set[str] = set()
        while True:
            docs, next_cursor = await client.list_docs_page(team_id, cursor)
            if allowed_space_ids:
                docs = [
                    doc
                    for doc in docs
                    if hierarchy.get_doc_space_id(doc) in allowed_space_ids
                ]
            listed.update(doc["id"] for doc in docs)
            permissions = await self._read_doc_permissions(
                docs, reader, token_owner_email, ctx
            )
            # Docs whose access couldn't be read keep what they have until the next
            # sync, which tries again.
            to_send = {
                doc["id"]
                for doc in docs
                if doc["id"] in permissions
                and (
                    date_updated_gt is None
                    or _timestamp_ms(doc.get("date_updated")) > date_updated_gt
                    or not indexed_docs.is_current(
                        team_id,
                        doc["id"],
                        fingerprint(permissions[doc["id"]].users),
                    )
                )
            }
            await indexed_docs.prepare(
                team_id,
                (
                    doc["id"]
                    for doc in docs
                    if doc["id"] in to_send or doc["id"] not in permissions
                ),
            )

            offset = (
                start_offset
                if cursor == (progress.doc_cursor if resume_docs else None)
                else 0
            )
            for index in range(offset, len(docs)):
                if ctx.is_cancelled():
                    await ctx.fail("Cancelled by user")
                    return WorkspaceDocSyncResult(
                        checkpoint=checkpoint,
                        latest_doc_updated_ts=latest_doc_updated_ts,
                        emitted_since_checkpoint=emitted_since_checkpoint,
                    )

                clickup_doc = docs[index]
                doc_id = clickup_doc["id"]
                if doc_id not in to_send:
                    continue
                doc_updated_ts = _timestamp_ms(clickup_doc.get("date_updated"))

                await ctx.increment_scanned()
                try:
                    pages = await client.get_doc_pages(team_id, doc_id)
                    content = generate_doc_content(clickup_doc, pages)
                    content_id = await ctx.content_storage.save(content, "text/plain")
                    doc = map_doc_to_document(
                        clickup_doc, content, content_id, team_id, permissions[doc_id]
                    )
                    await ctx.emit(doc)
                    indexed_docs.sent(
                        team_id, doc_id, fingerprint(permissions[doc_id].users)
                    )
                    emitted_since_checkpoint += 1
                    latest_doc_updated_ts = max(
                        latest_doc_updated_ts,
                        min(doc_updated_ts, latest_allowed_ts),
                    )

                    if emitted_since_checkpoint >= CHECKPOINT_INTERVAL:
                        checkpoint = await self._save_workspace_progress(
                            ctx=ctx,
                            checkpoint=checkpoint,
                            team_id=team_id,
                            base_state=base_state,
                            progress=WorkspaceProgress(
                                phase=WorkspaceSyncPhase.DOCS,
                                task_page=0,
                                task_offset=0,
                                doc_cursor=cursor,
                                doc_offset=index + 1,
                                latest_task_updated_ts=latest_task_updated_ts,
                                latest_doc_updated_ts=latest_doc_updated_ts,
                                tasks_read_at=tasks_read_at,
                            ),
                        )
                        emitted_since_checkpoint = 0
                except Exception as e:
                    eid = f"clickup:doc:{clickup_doc.get('id', '?')}"
                    logger.warning("Error processing %s: %s", eid, e)
                    await ctx.emit_error(eid, str(e))

            checkpoint = await self._save_workspace_progress(
                ctx=ctx,
                checkpoint=checkpoint,
                team_id=team_id,
                base_state=base_state,
                progress=WorkspaceProgress(
                    phase=WorkspaceSyncPhase.DOCS,
                    doc_cursor=next_cursor,
                    doc_offset=0,
                    latest_task_updated_ts=latest_task_updated_ts,
                    latest_doc_updated_ts=latest_doc_updated_ts,
                    tasks_read_at=tasks_read_at,
                ),
            )
            emitted_since_checkpoint = 0
            if not next_cursor:
                break
            cursor = next_cursor
            start_offset = 0

        # A resumed listing starts halfway. The next sync sees all docs again.
        if not resume_docs:
            await remove_docs(ctx, indexed_docs, team_id, listed)

        return WorkspaceDocSyncResult(
            checkpoint=checkpoint,
            latest_doc_updated_ts=latest_doc_updated_ts,
            emitted_since_checkpoint=emitted_since_checkpoint,
        )

    async def _read_doc_permissions(
        self,
        docs: list[ClickUpApiDoc],
        reader: AccessReader,
        token_owner_email: str,
        ctx: SyncContext,
    ) -> dict[str, DocumentPermissions]:
        permissions: dict[str, DocumentPermissions] = {}
        for doc in docs:
            try:
                permissions[doc["id"]] = await reader.doc_permissions(
                    doc, token_owner_email
                )
            except ClickUpError as e:
                await ctx.emit_error(f"clickup:doc:{doc['id']}", str(e))
        return permissions

    async def _save_workspace_progress(
        self,
        *,
        ctx: SyncContext,
        checkpoint: ClickUpSyncCheckpoint,
        team_id: str,
        base_state: WorkspaceSyncState,
        progress: WorkspaceProgress,
    ) -> ClickUpSyncCheckpoint:
        checkpoint = checkpoint.with_workspace(
            team_id, base_state.with_progress(progress)
        )
        await ctx.save_checkpoint(checkpoint.to_json())
        return checkpoint

    def _task_in_allowed_space(
        self,
        task: Mapping[str, object],
        hierarchy: HierarchyLookup,
        allowed_space_ids: set[str],
    ) -> bool:
        task_list = task.get("list") or {}
        list_id = str(task_list.get("id", ""))
        space_id = hierarchy.get(list_id).get("space_id", "")
        return bool(space_id and space_id in allowed_space_ids)

    async def _build_hierarchy(
        self, client: ClickUpClient, team_id: str
    ) -> HierarchyLookup:
        """Pre-fetch workspace hierarchy to build a list_id → names lookup."""
        hierarchy = HierarchyLookup()
        raw_spaces = await client.list_spaces(team_id)
        for raw_space in raw_spaces:
            space = parse_space(raw_space)
            hierarchy.register_space(space.id)

            # Lists inside folders
            folders = await client.list_folders(space.id)
            for folder in folders:
                folder_id = str(folder["id"])
                hierarchy.register_folder(folder_id, space.id)
                folder_name = folder.get("name", "")
                lists = await client.list_lists_in_folder(folder_id)
                for lst in lists:
                    hierarchy.register_list(
                        lst["id"],
                        lst.get("name", ""),
                        space.name,
                        folder_name,
                        space_id=space.id,
                    )

            # Folderless lists
            folderless = await client.list_folderless_lists(space.id)
            for lst in folderless:
                hierarchy.register_list(
                    lst["id"],
                    lst.get("name", ""),
                    space.name,
                    space_id=space.id,
                )

        return hierarchy
