"""Chat streaming API routes.

Thin router extracted from the historical monolith.  Orchestrates request
setup (chat lookup, registry build, compaction, provider resolution) and
delegates the heavy streaming work to ``services/ai/streaming/`` modules.
"""

from __future__ import annotations

import asyncio
import json
import logging
import pathlib
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

import httpx
from anthropic.types import (
    ContentBlockParam,
    MessageParam,
    TextBlockParam,
)
from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from redis.asyncio import Redis

from agents.executor import _build_source_filter
from agents.models import Agent
from agents.repository import AgentRepository, AgentRunRepository
from approvals.reviewer import ApprovalReviewer
from attachments import expand_mentions, expand_uploads
from config import (
    AGENT_MAX_ITERATIONS,
    CONNECTOR_MANAGER_URL,
    MODEL_ROUTING_SHADOW_MODE,
    SANDBOX_URL,
)
from db import (
    ChatsRepository,
    CompactionsRepository,
    MessagesRepository,
    ProjectAttachmentsRepository,
    ProjectsRepository,
    SkillsRepository,
)
from db.configuration import ConfigurationRepository
from db.documents import DocumentsRepository
from db.model_providers import ModelsRepository
from db.groups import GroupRepository
from db.messages import owner_replied
from db.models import (
    Chat,
    ProjectAttachmentType,
    Source,
    UserConfiguration,
    filter_sources_for_user,
)
from db.tool_approvals import (
    ToolApproval,
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from db.uploads import UploadsRepository
from db.users import UsersRepository
from email_service.repository import can_send_email
from extensions import UsageDeniedError, enforce_usage_gates, extension_tool_handlers
from memory import MemoryMode, resolve_memory_mode
from prompts import (
    build_agent_chat_system_prompt,
    build_chat_system_prompt,
    local_folder_section,
    stamp_sent_at,
)
from provider_cache import ResolvedModel
from providers import LLMProvider
from scheduled_tasks.repository import ScheduledTaskRunsRepository
from scheduled_tasks.service import ScheduledTaskService
from schemas.api import SteeringMessageRequest
from services.chat_memories import ChatMemory, notify_turn_started, open_chat_memory
from services.compaction import ConversationCompactor
from services.model_routing import (
    NoModelConfiguredError,
    NothingToRouteError,
    route_chat,
    start_shadow_routing,
)
from services.title_generation import generate_title_for_conversation
from services.usage import UsageContext, UsagePurpose, UsageTracker, track_usage
from state import AppState
from streaming.generate import (
    active_path_tool_call_ids,
    drop_empty_assistant_messages,
    interrupted_subagent_results,
    prepare_and_stream_chat,
    repair_interrupted_tool_calls,
    resumable_batch_ids_for_interventions,
    unanswered_tool_calls,
)
from streaming.persist import (
    EndOfStreamReason,
    StreamErrorEvent,
    end_of_stream,
    persist_and_transform,
    sse_event,
)
from streaming.activity import (
    RunOutcome,
    list_running_chats,
    publish_scheduled_tasks_changed,
)
from streaming.run import (
    _CANCEL_TTL,
    _RUN_LOCK_TTL,
    SSE_HEADERS,
    SteeringQueueEntry,
    RunResult,
    _run_tasks_by_chat,
    cancel_key,
    clear_producer_task,
    consume_run,
    enqueue_steering_message,
    run_lock_key,
    run_producer,
    set_producer_task,
    steering_queue_has_pending,
    stream_key,
)
from subagents.handler import (
    BuiltSubagentTools,
    DelegateDependencies,
    DelegateToolHandler,
)
from subagents.repository import SubagentRunsRepository
from subagents.results import end_interrupted_call
from subagents.runner import SubagentToolset
from subagents.supervisor import SubagentSupervisor
from tools import (
    ChatHistoryToolHandler,
    ConnectorToolHandler,
    DocumentToolHandler,
    SearchToolHandler,
    ToolContext,
    ToolHandler,
    ToolRegistry,
    WebToolHandler,
)
from tools.connector_handler import (
    SearchOperator,
    ToolsetSummary,
    fetch_active_sources_from_connector_manager,
)
from tools.local_tool_handler import (
    LocalFolder,
    LocalFolderUnavailable,
    LocalToolHandler,
    NoFolderToolHandler,
)
from tools.mcp_capability_handler import McpCapabilityHandler
from tools.meta_handler import (
    MetaToolHandler,
    OnLoad,
    loaded_tools_from_history,
)
from tools.memory_handler import SAVE_MEMORY, MemoryToolHandler
from tools.omni_tool_result import OAuthRequiredPayload
from tools.sandbox_handler import SandboxToolHandler
from tools.widget_handler import WidgetToolHandler
from tools.search_handler import fetch_operator_values
from tools.ask_user_handler import AskUserHandler
from tools.skill_handler import SkillHandler
from tools.turn_builder import build_turn_tools
from tools.toolsets import (
    Toolset,
    build_builtin_toolsets,
    memory_toolset,
    scheduled_tasks_toolset,
)

router = APIRouter(tags=["chat"])
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Provider resolution helpers
# ---------------------------------------------------------------------------


async def _resolve_llm_provider(state: AppState, chat: Chat) -> ResolvedModel:
    """Resolve the LLM provider for a chat from the database.

    FAILS LOUD when the chat's model is no longer available — no silent
    fallback to a different model.
    """
    if not chat.model_id:
        raise HTTPException(status_code=503, detail="Chat has no model configured")

    resolved = await state.provider_cache.resolve_for_model(chat.model_id)
    if resolved is None:
        raise HTTPException(
            status_code=409,
            detail="This chat's model is no longer available. Please select a new model.",
        )
    return resolved


async def _route_auto_chat(state: AppState, chat: Chat) -> Chat:
    chat_messages = await MessagesRepository().get_active_path(chat.id)
    try:
        routed = await route_chat(state.provider_cache, chat, chat_messages)
    except NothingToRouteError:
        raise HTTPException(status_code=404, detail="No messages found for chat")
    except NoModelConfiguredError:
        raise HTTPException(
            status_code=503, detail="No models configured — cannot proceed"
        )
    if routed is None:
        raise HTTPException(status_code=404, detail="Chat thread not found")
    return routed


async def _model_selected_event(chat: Chat) -> str:
    if chat.model_id is None:
        raise ValueError(f"Routed chat {chat.id} has no model")
    record = await ModelsRepository().get(chat.model_id)
    if record is None:
        raise ValueError(f"Model {chat.model_id} of chat {chat.id} not found")
    return sse_event(
        "model_selected",
        {"modelId": record.id, "displayName": record.display_name},
    )


async def _with_leading_event(
    event: str, gen: AsyncGenerator[str, None]
) -> AsyncGenerator[str, None]:
    try:
        yield event
        async for item in gen:
            yield item
    finally:
        await gen.aclose()


async def _resolve_secondary_provider(state: AppState) -> ResolvedModel:
    """Resolve the secondary (lightweight) LLM provider from the database."""
    resolved = await state.provider_cache.resolve_secondary_or_default()
    if resolved is None:
        raise HTTPException(
            status_code=503, detail="No models configured — cannot proceed"
        )
    return resolved


# ---------------------------------------------------------------------------
# Registry building helpers
# ---------------------------------------------------------------------------


@dataclass
class RegistryResult:
    registry: ToolRegistry
    always_on_handlers: list[ToolHandler]
    connector_handler: ConnectorToolHandler | None
    toolsets: list[ToolsetSummary]
    builtin_toolsets: list[Toolset]
    sources: list[Source]
    search_operators: list[SearchOperator]
    sources_fetch_succeeded: bool = False
    local_tool_handler: LocalToolHandler | None = None


def _loaded_source_ids(
    loaded_tool_names: set[str], connector_handler: ConnectorToolHandler | None
) -> set[str]:
    if connector_handler is None:
        return set()
    return {
        action.source_id
        for tool_name, action in connector_handler.actions.items()
        if tool_name in loaded_tool_names
    }


def _inaccessible_intervention_ids(
    interventions: list[ToolApproval],
    visible_source_ids: set[str],
    *,
    sources_fetch_succeeded: bool,
) -> set[str]:
    """Return source-bound interventions to hide from this chat response.

    A failed source fetch is fail-closed for visibility, but is not proof that a
    source disappeared, so callers must not expire the returned interventions.
    """
    return {
        intervention.id
        for intervention in interventions
        if intervention.source_id is not None
        and (
            not sources_fetch_succeeded
            or intervention.source_id not in visible_source_ids
        )
    }


def _intervention_ids_to_expire(
    interventions: list[ToolApproval],
    visible_source_ids: set[str],
    *,
    sources_fetch_succeeded: bool,
) -> set[str]:
    if not sources_fetch_succeeded:
        return set()
    return _inaccessible_intervention_ids(
        interventions,
        visible_source_ids,
        sources_fetch_succeeded=True,
    )


async def _fetch_sources_from_connector_manager() -> list[Source] | None:
    try:
        return await fetch_active_sources_from_connector_manager(CONNECTOR_MANAGER_URL)
    except Exception as e:
        logger.warning(f"Failed to fetch sources from connector manager: {e}")
        return None


async def _noop_on_load(_: set[str]) -> None:
    return None


async def _build_registry(
    state: AppState,
    chat: Chat,
    is_admin: bool,
    loaded_toolsets: set[str],
    memory_enabled: bool,
    local_folder: LocalFolder | None,
    can_schedule: bool = False,
    for_subagent: bool = False,
    on_load: OnLoad | None = None,
) -> RegistryResult:
    registry = ToolRegistry()
    always_on_handlers: list[ToolHandler] = []

    fetched_sources = await _fetch_sources_from_connector_manager()
    sources_fetch_succeeded = fetched_sources is not None
    sources = filter_sources_for_user(fetched_sources or [], chat.user_id)

    connector_handler: ConnectorToolHandler | None = None
    toolsets: list[ToolsetSummary] = []
    search_operators: list[SearchOperator] = []

    connector_handler = ConnectorToolHandler(
        connector_manager_url=CONNECTOR_MANAGER_URL,
        user_id=chat.user_id,
        prefetched_sources=sources,
        documents_repo=DocumentsRepository(),
        sandbox_url=SANDBOX_URL,
        is_admin=is_admin,
    )
    await connector_handler._ensure_initialized()
    registry.register(connector_handler)

    if connector_handler.actions:
        toolsets = connector_handler.list_toolsets()

    if connector_handler.search_operators:
        search_operators = connector_handler.search_operators

    builtin_toolsets = await build_builtin_toolsets(state)
    if memory_enabled:
        memory_provider = state.memory_provider
        # Sub-agents can look things up but not change what is remembered.
        builtin_toolsets.append(memory_toolset(memory_provider, read_only=for_subagent))
        if not for_subagent:
            save_memory_handler = MemoryToolHandler(memory_provider, [SAVE_MEMORY])
            registry.register(save_memory_handler)
            always_on_handlers.append(save_memory_handler)
    if can_schedule:
        builtin_toolsets.append(
            scheduled_tasks_toolset(
                ScheduledTaskService(state.provider_cache, state.redis_client),
                can_email=await can_send_email(),
            )
        )

    meta_handler = MetaToolHandler(
        connector_handler=connector_handler,
        loaded=loaded_toolsets,
        on_load=on_load or _noop_on_load,
        searcher_client=state.searcher_tool.client,
        toolsets=builtin_toolsets,
    )
    await meta_handler.publish_tool_capabilities()
    registry.register(meta_handler)
    always_on_handlers.append(meta_handler)

    mcp_handler = McpCapabilityHandler(
        connector_manager_url=CONNECTOR_MANAGER_URL,
        searcher_client=state.searcher_tool.client,
        prefetched_sources=sources,
        prefetched_connectors=connector_handler.connector_catalog,
        user_id=chat.user_id,
    )
    await mcp_handler.refresh()
    if mcp_handler.has_capabilities():
        await mcp_handler.publish_capabilities()
        registry.register(mcp_handler)
        always_on_handlers.append(mcp_handler)

    active_sources = [s for s in sources if s.is_active and not s.is_deleted]
    connected_source_types = list({s.source_type for s in active_sources})
    operator_values: dict[str, list[str]] = {}
    if search_operators:
        operator_values = await fetch_operator_values(
            state.searcher_tool.client,
            search_operators,
            user_id=chat.user_id,
            admin_access=False,
            redis_client=state.redis_client,
        )

    search_handler = SearchToolHandler(
        searcher_tool=state.searcher_tool,
        search_operators=search_operators,
        connected_source_types=connected_source_types,
        operator_values=operator_values,
    )
    registry.register(search_handler)
    always_on_handlers.append(search_handler)

    web_search_provider = getattr(state, "web_search_provider", None)
    if web_search_provider is not None:
        web_handler = WebToolHandler(
            search_provider=web_search_provider,
            fetch_provider=getattr(state, "web_fetch_provider", None),
        )
        registry.register(web_handler)
        always_on_handlers.append(web_handler)

    for toolset in builtin_toolsets:
        registry.register(toolset)
        always_on_handlers.append(toolset)

    for extension_handler in await extension_tool_handlers(state):
        registry.register(extension_handler)
        always_on_handlers.append(extension_handler)

    chat_history_handler = ChatHistoryToolHandler(
        searcher=state.searcher_tool.client,
        chats_repo=ChatsRepository(),
        messages_repo=MessagesRepository(),
    )
    registry.register(chat_history_handler)
    always_on_handlers.append(chat_history_handler)

    ask_user_handler = AskUserHandler()
    registry.register(ask_user_handler)
    always_on_handlers.append(ask_user_handler)

    content_storage = getattr(state, "content_storage", None)
    document_handler = DocumentToolHandler(
        content_storage=content_storage,
        documents_repo=DocumentsRepository(),
        sandbox_url=SANDBOX_URL,
        connector_manager_url=CONNECTOR_MANAGER_URL,
    )
    registry.register(document_handler)
    always_on_handlers.append(document_handler)

    if SANDBOX_URL:
        sandbox_handler = SandboxToolHandler(sandbox_url=SANDBOX_URL)
        registry.register(sandbox_handler)
        always_on_handlers.append(sandbox_handler)

    widget_handler = WidgetToolHandler(sandbox_url=SANDBOX_URL)
    registry.register(widget_handler)
    always_on_handlers.append(widget_handler)

    skills_dir = pathlib.Path(__file__).resolve().parent.parent / "skills"
    skill_handler = SkillHandler(
        skills_dir=skills_dir,
        searcher_client=state.searcher_tool.client,
        connector_manager_url=CONNECTOR_MANAGER_URL,
        skills_repository=SkillsRepository(),
        skill_user_id=chat.user_id,
        allowed_source_ids={
            source.id
            for source in sources
            if source.is_active and not source.is_deleted
        },
    )
    await skill_handler.refresh_library_skills()
    await skill_handler.refresh_connector_skills()
    if skill_handler.has_skills():
        await skill_handler.publish_skill_capabilities()
        registry.register(skill_handler)
        always_on_handlers.append(skill_handler)

    local_tool_handler = await _build_local_tool_handler(state, chat, local_folder)
    if local_tool_handler is not None:
        registry.register(local_tool_handler)
        always_on_handlers.append(local_tool_handler)
    elif chat.agent_id is None:
        registry.register(NoFolderToolHandler())

    return RegistryResult(
        registry=registry,
        always_on_handlers=always_on_handlers,
        connector_handler=connector_handler,
        toolsets=toolsets,
        builtin_toolsets=builtin_toolsets,
        sources=sources,
        sources_fetch_succeeded=sources_fetch_succeeded,
        search_operators=search_operators,
        local_tool_handler=local_tool_handler,
    )


async def _build_local_tool_handler(
    state: AppState, chat: Chat, folder: LocalFolder | None
) -> LocalToolHandler | None:
    """Local file tools, only for a run the desktop app started in one of its folders.

    Agent chats never get them: their registry is built elsewhere.
    """
    redis_client = state.redis_client
    if folder is None or chat.agent_id is not None or redis_client is None:
        return None
    try:
        return await LocalToolHandler.for_folder(folder, redis_client)
    except LocalFolderUnavailable as err:
        raise HTTPException(status_code=409, detail=str(err)) from err


async def _build_delegate_handler(
    state: AppState,
    chat: Chat,
    *,
    chat_model: ResolvedModel,
    is_admin: bool,
    memory_enabled: bool,
    user_name: str | None,
    user_email: str | None,
    user_configuration: UserConfiguration | None,
    compactor: ConversationCompactor,
    approvals_repo: ToolApprovalsRepository,
    local_folder: LocalFolder | None,
    approval_reviewer: ApprovalReviewer,
) -> DelegateToolHandler:
    # Every sub-agent of the chat shares one fetch of sources, connector
    # catalog, skills and operator values. Only the meta handler, which tracks
    # the tools a sub-agent has loaded, is built per sub-agent.
    shared: RegistryResult | None = None
    shared_lock = asyncio.Lock()

    async def build_subagent_tools(loaded: set[str]) -> BuiltSubagentTools:
        nonlocal shared
        async with shared_lock:
            if shared is None:
                shared = await _build_registry(
                    state,
                    chat,
                    is_admin=is_admin,
                    loaded_toolsets=set(),
                    memory_enabled=memory_enabled,
                    local_folder=local_folder,
                    for_subagent=True,
                )
            result = shared
        registry = result.registry
        always_on_handlers = result.always_on_handlers
        shared_meta = next(
            (h for h in always_on_handlers if isinstance(h, MetaToolHandler)), None
        )
        if shared_meta is not None and result.connector_handler is not None:
            own_meta = MetaToolHandler(
                connector_handler=result.connector_handler,
                loaded=loaded,
                on_load=_noop_on_load,
                searcher_client=state.searcher_tool.client,
                toolsets=result.builtin_toolsets,
            )
            registry = registry.with_handler_replaced(shared_meta, own_meta)
            always_on_handlers = [
                own_meta if h is shared_meta else h for h in always_on_handlers
            ]
        return BuiltSubagentTools(
            toolset=SubagentToolset(
                registry=registry,
                always_on_handlers=always_on_handlers,
                connector_handler=result.connector_handler,
                loaded_tools=loaded,
            ),
            sources=result.sources,
            toolsets=result.toolsets,
        )

    return DelegateToolHandler(
        DelegateDependencies(
            chat_id=chat.id,
            chat_user_id=chat.user_id,
            chat_model=chat_model,
            enabled_models=await ModelsRepository().list_active(),
            resolve_model=state.provider_cache.resolve_for_model,
            build_tools=build_subagent_tools,
            user_name=user_name,
            user_email=user_email,
            user_configuration=user_configuration,
            include_web_search=getattr(state, "web_search_provider", None) is not None,
            include_fetch_web_page=getattr(state, "web_fetch_provider", None)
            is not None,
            redis_client=state.redis_client,
            runs_repo=SubagentRunsRepository(),
            compactor=compactor,
            approvals_repo=approvals_repo,
            approval_reviewer=approval_reviewer,
        )
    )


async def _load_project_context(
    chat: Chat, user_email: str | None
) -> tuple[str | None, list[str] | None]:
    """Resolve project instructions and context pointers for a project chat.

    Returns (instructions, context_lines); both None when the chat has no
    project or the project is inaccessible — the chat still proceeds without
    project context rather than failing.
    """
    if not chat.project_id:
        return None, None

    project = await ProjectsRepository().get(chat.project_id)
    if not project or project.user_id != chat.user_id:
        return None, None

    attachments = await ProjectAttachmentsRepository().list_for_project(project.id)
    document_ids = [
        a.document_id
        for a in attachments
        if a.attachment_type == ProjectAttachmentType.DOCUMENT and a.document_id
    ]
    context_lines: list[str] = []
    if document_ids and user_email:
        documents = await DocumentsRepository().get_readable_by_ids(
            document_ids,
            user_email,
            await GroupRepository().find_groups_for_user(user_email),
        )
        for document_id in document_ids:
            document = documents.get(document_id)
            if document:
                title = document.title or "Untitled document"
                context_lines.append(f"{title} [_ref:{document.id}]")

    return project.instructions, (context_lines or None)


async def _build_agent_chat_registry(
    state: AppState, agent: Agent, is_admin: bool, user_id: str
) -> RegistryResult:
    registry = ToolRegistry()
    always_on_handlers: list[ToolHandler] = []

    fetched_sources = await _fetch_sources_from_connector_manager()
    sources_fetch_succeeded = fetched_sources is not None
    sources = filter_sources_for_user(fetched_sources or [], user_id)

    source_filter = _build_source_filter(agent) if agent.agent_type == "user" else None

    search_operators: list[SearchOperator] = []
    connector_handler = ConnectorToolHandler(
        connector_manager_url=CONNECTOR_MANAGER_URL,
        user_id=user_id,
        prefetched_sources=sources,
        source_filter=source_filter,
        documents_repo=DocumentsRepository(),
        is_admin=is_admin,
    )
    await connector_handler._ensure_initialized()
    if connector_handler.search_operators:
        search_operators = connector_handler.search_operators

    mcp_handler = McpCapabilityHandler(
        connector_manager_url=CONNECTOR_MANAGER_URL,
        searcher_client=state.searcher_tool.client,
        prefetched_sources=sources,
        prefetched_connectors=connector_handler.connector_catalog,
        source_filter=source_filter,
        user_id=user_id,
    )
    await mcp_handler.refresh()
    if mcp_handler.has_capabilities():
        await mcp_handler.publish_capabilities()
        registry.register(mcp_handler)
        always_on_handlers.append(mcp_handler)

    active_sources = [s for s in sources if s.is_active and not s.is_deleted]
    connected_source_types = list({s.source_type for s in active_sources})
    operator_values: dict[str, list[str]] = {}
    if search_operators:
        operator_values = await fetch_operator_values(
            state.searcher_tool.client,
            search_operators,
            user_id=user_id,
            admin_access=agent.agent_type == "org",
            redis_client=state.redis_client,
        )

    search_handler = SearchToolHandler(
        searcher_tool=state.searcher_tool,
        search_operators=search_operators,
        connected_source_types=connected_source_types,
        operator_values=operator_values,
    )
    registry.register(search_handler)
    always_on_handlers.append(search_handler)

    web_search_provider = getattr(state, "web_search_provider", None)
    if web_search_provider is not None:
        web_handler = WebToolHandler(
            search_provider=web_search_provider,
            fetch_provider=getattr(state, "web_fetch_provider", None),
        )
        registry.register(web_handler)
        always_on_handlers.append(web_handler)

    # Agent chats have no meta-tools to load toolsets with, so their tools are always on.
    for toolset in await build_builtin_toolsets(state):
        for toolset_handler in toolset.handlers:
            registry.register(toolset_handler)
            always_on_handlers.append(toolset_handler)

    for extension_handler in await extension_tool_handlers(state):
        registry.register(extension_handler)
        always_on_handlers.append(extension_handler)

    chat_history_handler = ChatHistoryToolHandler(
        searcher=state.searcher_tool.client,
        chats_repo=ChatsRepository(),
        messages_repo=MessagesRepository(),
    )
    registry.register(chat_history_handler)
    always_on_handlers.append(chat_history_handler)

    content_storage = getattr(state, "content_storage", None)
    document_handler = DocumentToolHandler(
        content_storage=content_storage,
        documents_repo=DocumentsRepository(),
        sandbox_url=SANDBOX_URL,
        connector_manager_url=CONNECTOR_MANAGER_URL,
    )
    registry.register(document_handler)
    always_on_handlers.append(document_handler)

    if SANDBOX_URL:
        sandbox_handler = SandboxToolHandler(sandbox_url=SANDBOX_URL)
        registry.register(sandbox_handler)
        always_on_handlers.append(sandbox_handler)

    skills_dir = pathlib.Path(__file__).resolve().parent.parent / "skills"
    skill_handler = SkillHandler(
        skills_dir=skills_dir,
        searcher_client=state.searcher_tool.client,
        connector_manager_url=CONNECTOR_MANAGER_URL,
        skills_repository=SkillsRepository(),
        skill_user_id=agent.user_id,
        allowed_source_ids={
            source.id
            for source in sources
            if source.is_active and not source.is_deleted
        },
    )
    await skill_handler.refresh_library_skills()
    await skill_handler.refresh_connector_skills()
    if skill_handler.has_skills():
        await skill_handler.publish_skill_capabilities()
        registry.register(skill_handler)
        always_on_handlers.append(skill_handler)

    return RegistryResult(
        registry=registry,
        always_on_handlers=always_on_handlers,
        connector_handler=None,
        toolsets=[],
        builtin_toolsets=[],
        sources=sources,
        sources_fetch_succeeded=sources_fetch_succeeded,
        search_operators=search_operators,
    )


# ---------------------------------------------------------------------------
# Title-generation helper
# ---------------------------------------------------------------------------


def _extract_text_for_title(
    content: str | list[ContentBlockParam] | None,
) -> str | None:
    if isinstance(content, str):
        text = content.strip()
        return text if text else None

    if not isinstance(content, list):
        return None

    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "text":
            continue
        text = block.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())

    if not parts:
        return None
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Route: stream status
# ---------------------------------------------------------------------------


@router.get("/chat/{chat_id}/stream/status")
async def stream_status(
    request: Request, chat_id: str = Path(..., description="Chat thread ID")
):
    redis_client = getattr(request.app.state, "redis_client", None)
    messages_repo = MessagesRepository()
    approvals_repo = ToolApprovalsRepository()
    active_tool_call_ids_set = await active_path_tool_call_ids(messages_repo, chat_id)
    pending_approval = bool(
        await approvals_repo.list_for_chat(
            chat_id=chat_id,
            approval_type=ToolApprovalType.APPROVAL,
            statuses={ToolApprovalStatus.PENDING},
            active_tool_call_ids=active_tool_call_ids_set,
        )
    )
    pending_oauth = bool(
        await approvals_repo.list_for_chat(
            chat_id=chat_id,
            approval_type=ToolApprovalType.OAUTH,
            statuses={ToolApprovalStatus.PENDING},
            active_tool_call_ids=active_tool_call_ids_set,
        )
    )
    if redis_client is None:
        raise HTTPException(status_code=500, detail="Redis client is not initialized")

    return {
        "running": bool(await redis_client.exists(run_lock_key(chat_id))),
        "resumable": bool(await redis_client.exists(stream_key(chat_id))),
        "pending_approval": pending_approval,
        "pending_oauth": pending_oauth,
        "pending_steering": await steering_queue_has_pending(redis_client, chat_id),
    }


@router.get("/users/{user_id}/running-chats")
async def running_chats(
    request: Request, user_id: str = Path(..., description="User ID")
):
    redis_client = request.app.state.redis_client
    if redis_client is None:
        raise HTTPException(status_code=500, detail="Redis client is not initialized")
    return {"chat_ids": await list_running_chats(redis_client, user_id, run_lock_key)}


# ---------------------------------------------------------------------------
# Route: steering enqueue
# ---------------------------------------------------------------------------


@router.post("/chat/{chat_id}/steering")
async def enqueue_chat_steering(
    request: Request,
    payload: SteeringMessageRequest,
    chat_id: str = Path(..., description="Chat thread ID"),
):
    """Atomically enqueue a message for an active chat run."""
    if await ChatsRepository().get(chat_id) is None:
        raise HTTPException(status_code=404, detail="Chat thread not found")

    redis_client = getattr(request.app.state, "redis_client", None)
    if redis_client is None:
        raise HTTPException(status_code=503, detail="Redis client is not initialized")

    message = payload.message
    result = await enqueue_steering_message(
        redis_client,
        chat_id,
        payload.message_id,
        message,
    )
    if result == "accepted":
        return JSONResponse(
            {"status": "queued", "queued": True, "message_id": payload.message_id},
            status_code=202,
        )
    if result.startswith("persisted:"):
        persisted_message_id = result.removeprefix("persisted:")
        if not persisted_message_id:
            raise HTTPException(
                status_code=500, detail="Invalid persisted steering result"
            )
        return {
            "status": "persisted",
            "persisted": True,
            "message_id": persisted_message_id,
            "client_message_id": payload.message_id,
        }
    if result == "closing":
        return JSONResponse(
            {"status": "closing"},
            status_code=409,
            headers={"X-Chat-Run-Closing": "true"},
        )
    if result == "inactive":
        return {"status": "inactive"}
    raise HTTPException(status_code=500, detail="Invalid steering enqueue result")


# ---------------------------------------------------------------------------
# Route: stream chat (main handler)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Stream chat handler
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedRun:
    """A chat turn that is ready to be generated."""

    chat: Chat
    events: AsyncGenerator[str, None]
    parent_id: str | None


async def route_if_needed(state: AppState, chat: Chat) -> tuple[Chat, bool]:
    """The chat with its model, and whether it was picked just now."""
    if not chat.needs_routing:
        return chat, False
    return await _route_auto_chat(state, chat), True


async def prepare_run(
    state: AppState,
    chat: Chat,
    llm_provider: ResolvedModel,
    *,
    routed: bool,
    auto_start: bool = False,
    local_folder: LocalFolder | None = None,
) -> PreparedRun | None:
    """Set up the chat's next turn. None if nothing is waiting for a reply."""
    chat_id = chat.id
    redis_client = state.redis_client
    messages_repo = MessagesRepository()
    approvals_repo = ToolApprovalsRepository()
    chat_messages = await messages_repo.get_active_path(chat_id)

    # Shared state scoped to this request
    memory: ChatMemory | None = None
    pending_interventions: list[ToolApproval] = []

    if chat.agent_id:
        # ---- Agent chat setup ----
        agent_repo = AgentRepository()
        agent = await agent_repo.get_agent(chat.agent_id)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")

        users_repo = UsersRepository()
        chat_user = await users_repo.find_by_id(chat.user_id)
        if not chat_user:
            raise HTTPException(status_code=404, detail="Chat user not found")

        if agent.agent_type == "org":
            if chat_user.role != "admin":
                raise HTTPException(
                    status_code=403,
                    detail="Admin access required for org agent chats",
                )
        elif agent.user_id != chat.user_id:
            raise HTTPException(
                status_code=403,
                detail="Only the agent owner can chat with this agent",
            )

        is_org_agent = agent.agent_type == "org"
        tool_user_id = None if is_org_agent else agent.user_id
        tool_skip_perm = is_org_agent

        user_email = chat_user.email
        user_name = chat_user.full_name
        user_configuration = chat_user.configuration

        if not chat_messages:
            if auto_start:
                chat_messages = []
            else:
                raise HTTPException(
                    status_code=404, detail="No messages found for chat"
                )

        is_admin = chat_user.role == "admin"
        build_result = await _build_agent_chat_registry(
            state,
            agent,
            is_admin=is_admin,
            user_id=chat.user_id,
        )
        registry = build_result.registry
        loaded_toolsets: set[str] = set()
        pending_interventions = []

        run_repo = AgentRunRepository()
        runs = await run_repo.list_runs(agent.id, limit=20)
        active_sources = [
            s for s in build_result.sources if s.is_active and not s.is_deleted
        ]

        system_prompt = build_agent_chat_system_prompt(
            agent,
            runs,
            active_sources,
            user_name=user_name,
            user_email=user_email,
            user_configuration=user_configuration,
            include_web_search=getattr(state, "web_search_provider", None) is not None,
            include_fetch_web_page=getattr(state, "web_fetch_provider", None)
            is not None,
        )

        messages: list[MessageParam] = [
            stamp_sent_at(
                cast(MessageParam, dict(msg.message)),
                msg.created_at,
                user_configuration,
            )
            for msg in chat_messages
        ]
        needs_start = not messages or messages[-1].get("role") != "user"
        if auto_start and needs_start:
            # "Go." is never stored, so the next turn's history doesn't
            # contain it and can't match it anyway. Its time only tells
            # the agent when the chat started.
            messages.append(
                stamp_sent_at(
                    {"role": "user", "content": "Go."},
                    datetime.now(UTC),
                    user_configuration,
                )
            )

    else:
        # ---- Regular chat setup ----
        tool_user_id = chat.user_id
        tool_skip_perm = False
        user_email: str | None = None
        user_name: str | None = None
        user_configuration: UserConfiguration | None = None
        is_admin = False
        if chat.user_id:
            users_repo = UsersRepository()
            user = await users_repo.find_by_id(chat.user_id)
            if user:
                user_email = user.email
                user_name = user.full_name
                user_configuration = user.configuration
                is_admin = user.role == "admin"

        if not chat_messages:
            raise HTTPException(status_code=404, detail="No messages found for chat")

        # Refused before the turn touches memory, so a folder the app stopped sharing
        # leaves nothing behind.
        await _build_local_tool_handler(state, chat, local_folder)

        if MODEL_ROUTING_SHADOW_MODE and not routed and len(chat_messages) == 1:
            start_shadow_routing(state.provider_cache, chat, chat_messages[0])

        messages = [
            stamp_sent_at(
                cast(MessageParam, dict(msg.message)),
                msg.created_at,
                user_configuration,
            )
            for msg in chat_messages
        ]

        global_configuration = (
            await ConfigurationRepository().get_global_configuration()
        )
        if (
            resolve_memory_mode(
                user_configuration.memory_mode if user_configuration else None,
                global_configuration.memory_mode_default,
            )
            == MemoryMode.ON
        ):
            memory = await open_chat_memory(
                state.memory_provider,
                chat_id,
                chat.user_id,
                chat.project_id,
            )
        await notify_turn_started(
            state.memory_provider,
            chat,
            chat_messages,
            memory_on=memory is not None,
        )

        # A run nobody is watching could be talked into scheduling more of them by
        # something it reads.
        can_schedule = global_configuration.scheduled_tasks_enabled and (
            chat.scheduled_run_id is None or owner_replied(chat_messages)
        )
        loaded_toolsets = set()

        build_result = await _build_registry(
            state,
            chat,
            is_admin=is_admin,
            loaded_toolsets=loaded_toolsets,
            memory_enabled=memory is not None,
            local_folder=local_folder,
            can_schedule=can_schedule,
        )
        if build_result.connector_handler is not None:
            loaded_toolsets.update(
                loaded_tools_from_history(
                    messages,
                    build_result.connector_handler,
                    build_result.builtin_toolsets,
                )
            )
        registry = build_result.registry

        active_tool_call_ids_set = {
            tool_use["id"] for tool_use in unanswered_tool_calls(messages)
        }
        pending_interventions = await approvals_repo.list_for_chat(
            chat_id=chat_id,
            statuses={
                ToolApprovalStatus.PENDING,
                ToolApprovalStatus.APPROVED,
                ToolApprovalStatus.DENIED,
            },
            active_tool_call_ids=active_tool_call_ids_set,
        )
        oauth_intervention_statuses = {
            ToolApprovalStatus.PENDING,
            ToolApprovalStatus.APPROVED,
        }
        pending_interventions = [
            intervention
            for intervention in pending_interventions
            if intervention.approval_type == ToolApprovalType.APPROVAL
            or (
                intervention.approval_type == ToolApprovalType.OAUTH
                and intervention.status in oauth_intervention_statuses
            )
        ]

        visible_source_ids = {
            source.id
            for source in build_result.sources
            if source.is_active and not source.is_deleted
        }
        inaccessible_intervention_ids = _inaccessible_intervention_ids(
            pending_interventions,
            visible_source_ids,
            sources_fetch_succeeded=build_result.sources_fetch_succeeded,
        )
        for intervention_id in _intervention_ids_to_expire(
            pending_interventions,
            visible_source_ids,
            sources_fetch_succeeded=build_result.sources_fetch_succeeded,
        ):
            await approvals_repo.update_status(
                intervention_id, ToolApprovalStatus.EXPIRED, chat.user_id
            )
        pending_interventions = [
            intervention
            for intervention in pending_interventions
            if intervention.id not in inaccessible_intervention_ids
        ]

        active_sources = [
            s for s in build_result.sources if s.is_active and not s.is_deleted
        ]

        loaded_source_ids = _loaded_source_ids(
            loaded_toolsets, build_result.connector_handler
        )
        project_instructions, project_context_lines = await _load_project_context(
            chat, user_email
        )
        system_prompt = build_chat_system_prompt(
            active_sources,
            toolsets=build_result.toolsets,
            loaded_source_ids=loaded_source_ids,
            user_name=user_name,
            user_email=user_email,
            memory_enabled=memory is not None,
            user_configuration=user_configuration,
            include_web_search=getattr(state, "web_search_provider", None) is not None,
            include_fetch_web_page=getattr(state, "web_fetch_provider", None)
            is not None,
            project_instructions=project_instructions,
            project_context_lines=project_context_lines,
            local_folder=(
                local_folder_section(
                    build_result.local_tool_handler.folder_label,
                    build_result.local_tool_handler.read_only,
                    build_result.local_tool_handler.allow_commands,
                )
                if build_result.local_tool_handler is not None
                else None
            ),
            project_id=chat.project_id,
            scheduled=chat.scheduled_run_id is not None,
            can_schedule=can_schedule,
        )

    # ---- Common setup (repair, compaction, etc.) ----
    intervention_tool_call_ids = {
        approval.chat_tool_call_id
        for approval in pending_interventions
        if approval.chat_tool_call_id is not None
    }
    preserved_batch_ids = resumable_batch_ids_for_interventions(
        messages, intervention_tool_call_ids
    )
    if intervention_tool_call_ids:
        # Only the newest terminal intervention batch can ever be resumed;
        # expire every other intervention so stale records stop bypassing the
        # no-new-message guard and stop showing up in stream status.
        kept_interventions = [
            approval
            for approval in pending_interventions
            if approval.chat_tool_call_id in preserved_batch_ids
        ]
        for approval in pending_interventions:
            if approval.chat_tool_call_id not in preserved_batch_ids:
                await approvals_repo.update_status(
                    approval.id, ToolApprovalStatus.EXPIRED, chat.user_id
                )
        pending_interventions = kept_interventions
    delegate_results = await interrupted_subagent_results(
        messages,
        chat_id=chat_id,
        skip_tool_call_ids=preserved_batch_ids,
        resolved_by=chat.user_id,
    )
    # Sub-agents still waiting on a tool call the chat has moved
    # past will never be resumed, so end them now.
    for tool_call_id in (
        await SubagentRunsRepository().waiting_calls(chat_id) - preserved_batch_ids
    ):
        await end_interrupted_call(chat_id, tool_call_id, resolved_by=chat.user_id)

    messages, repaired_tool_calls = repair_interrupted_tool_calls(
        messages,
        preserve_tool_call_ids=preserved_batch_ids,
        known_results=delegate_results,
    )
    if repaired_tool_calls:
        logger.warning(
            f"Inserted {repaired_tool_calls} failed tool_result placeholder(s) for interrupted tool calls in chat {chat_id}"
        )
    before = len(messages)
    messages = drop_empty_assistant_messages(messages)
    dropped = before - len(messages)
    if dropped:
        logger.warning(
            f"Dropped {dropped} empty assistant message(s) from history for chat {chat_id}"
        )

    # Check for no-new-user or pending intervention BEFORE expanding uploads
    # and mentions, so completed-stream reconnects do not refetch. A queued
    # steering message is also a valid reason to start a recovery run.
    last_message_role = messages[-1].get("role") if messages else None
    # A turn that stopped at a limit leaves an assistant row that can be
    # empty, and empty rows are dropped from ``messages`` above. Check the
    # stored leaf so a reconnect does not rerun the turn; only Continue does.
    leaf_error = chat_messages[-1].error if chat_messages else None
    leaf_awaits_continue = leaf_error is not None and "kind" in leaf_error
    pending_steering = redis_client is not None and await steering_queue_has_pending(
        redis_client, chat_id
    )
    if (
        not pending_interventions
        and not pending_steering
        and (last_message_role != "user" or leaf_awaits_continue)
    ):
        logger.info(
            f"Last message is not from user, no processing needed. Chat ID: {chat_id}"
        )

        return None

    storage = state.content_storage
    if storage is not None:
        messages = await expand_uploads(
            messages,
            chat_id=chat_id,
            storage=storage,
            uploads_repo=UploadsRepository(),
            sandbox_url=SANDBOX_URL,
            user_id=chat.user_id,
            supports_vision=llm_provider.supports_vision,
        )

    user_groups = None
    if user_email and not tool_skip_perm:
        try:
            user_groups = await GroupRepository().find_groups_for_user(user_email)
        except Exception as error:
            logger.error(
                "Group lookup failed for %s — failing closed. Mentions will not be expanded.",
                user_email,
                exc_info=True,
            )
            raise HTTPException(
                status_code=500,
                detail="Failed to verify permissions for document mentions. Please try again.",
            ) from error

    document_handler = DocumentToolHandler(
        content_storage=state.content_storage,
        documents_repo=DocumentsRepository(),
        sandbox_url=SANDBOX_URL,
        connector_manager_url=CONNECTOR_MANAGER_URL,
    )
    messages = await expand_mentions(
        messages,
        chat_id=chat_id,
        doc_handler=document_handler,
        user_id=tool_user_id,
        user_email=user_email,
        skip_permission_check=tool_skip_perm,
        user_groups=user_groups,
    )

    async def transform_steering_message(
        entry: SteeringQueueEntry,
    ) -> MessageParam:
        transformed = [cast(MessageParam, entry.message)]
        if storage is not None:
            transformed = await expand_uploads(
                transformed,
                chat_id=chat_id,
                storage=storage,
                uploads_repo=UploadsRepository(),
                sandbox_url=SANDBOX_URL,
                user_id=chat.user_id,
            )
        transformed = await expand_mentions(
            transformed,
            chat_id=chat_id,
            doc_handler=document_handler,
            user_id=tool_user_id,
            user_email=user_email,
            skip_permission_check=tool_skip_perm,
            user_groups=user_groups,
        )
        if len(transformed) != 1:
            raise ValueError("Steering message expansion returned an invalid message")
        # The run persists a steering message before injecting it, and the
        # next turn stamps it with that row's created_at. Using the same
        # time here keeps the message identical across turns. Without Redis
        # nothing is persisted, so the injection time is all there is.
        stored = await messages_repo.get_by_id_in_chat(chat_id, entry.client_message_id)
        sent_at = stored.created_at if stored is not None else datetime.now(UTC)
        return stamp_sent_at(transformed[0], sent_at, user_configuration)

    # Compaction
    secondary_provider = await _resolve_secondary_provider(state)

    compaction_usage_ctx = UsageContext(
        user_id=chat.user_id,
        model_id=secondary_provider.model_record_id,
        model_name=secondary_provider.model_name,
        provider_type=secondary_provider.provider.provider_type,
        purpose=UsagePurpose.COMPACTION,
        chat_id=chat_id,
    )

    def _on_compaction_usage(usage):
        track_usage(
            compaction_usage_ctx,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_creation_tokens=usage.cache_creation_tokens,
        )

    compactor = ConversationCompactor(
        llm_provider=secondary_provider.provider,
        model_name=secondary_provider.model_name,
        on_usage=_on_compaction_usage,
        before_call=lambda: enforce_usage_gates(compaction_usage_ctx),
    )
    subagents: SubagentSupervisor | None = None
    approval_reviewer: ApprovalReviewer | None = None
    if not chat.agent_id:
        approval_reviewer = ApprovalReviewer(
            chat_id=chat_id,
            user_id=chat.user_id,
            resolve_model=state.provider_cache.resolve_secondary_or_default,
        )
        delegate_handler = await _build_delegate_handler(
            state,
            chat,
            chat_model=llm_provider,
            is_admin=is_admin,
            memory_enabled=memory is not None,
            user_name=user_name,
            user_email=user_email,
            user_configuration=user_configuration,
            compactor=compactor,
            approvals_repo=approvals_repo,
            local_folder=local_folder,
            approval_reviewer=approval_reviewer,
        )
        registry.register(delegate_handler)
        build_result.always_on_handlers.append(delegate_handler)
        subagents = delegate_handler.supervisor
    initial_tools = build_turn_tools(
        build_result.always_on_handlers,
        build_result.connector_handler,
        loaded_toolsets,
    )

    parent_id = chat_messages[-1].id if chat_messages else None
    gen = prepare_and_stream_chat(
        chat_id=chat_id,
        redis_client=redis_client,
        chat_messages=chat_messages,
        messages=messages,
        compactor=compactor,
        compactions_repo=CompactionsRepository(),
        target_provider=llm_provider.provider,
        initial_tools=initial_tools,
        llm_provider=llm_provider.provider,
        model_record_id=llm_provider.model_record_id,
        model_name=llm_provider.model_name,
        chat_user_id=chat.user_id,
        tool_user_id=tool_user_id,
        user_email=user_email,
        user_groups=user_groups,
        user_configuration=user_configuration,
        tool_skip_perm=tool_skip_perm,
        system_prompt=system_prompt,
        registry=registry,
        always_on_handlers=build_result.always_on_handlers,
        connector_handler=build_result.connector_handler,
        loaded_toolsets=loaded_toolsets,
        memory=memory,
        project_id=chat.project_id,
        approvals_repo=approvals_repo,
        pending_interventions=pending_interventions,
        transform_steering_message=transform_steering_message,
        subagents=subagents,
        agent_id=chat.agent_id,
        approval_reviewer=approval_reviewer,
    )
    if routed:
        gen = _with_leading_event(await _model_selected_event(chat), gen)

    return PreparedRun(chat=chat, events=gen, parent_id=parent_id)


async def start_run(
    redis_client: Redis, run: PreparedRun
) -> asyncio.Task[RunResult] | None:
    """Generate the turn in the background. None if the chat already has a run."""
    chat_id = run.chat.id
    # Single producer per chat
    got_lock = await redis_client.set(
        run_lock_key(chat_id), "open", nx=True, ex=_RUN_LOCK_TTL
    )
    if not got_lock:
        return None

    await redis_client.delete(stream_key(chat_id))
    await redis_client.delete(cancel_key(chat_id))
    task = asyncio.create_task(_produce(redis_client, run))
    set_producer_task(chat_id, task)
    task.add_done_callback(lambda done: clear_producer_task(chat_id, done))
    return task


async def _produce(redis_client: Redis, run: PreparedRun) -> RunResult:
    chat = run.chat
    # What a cancelled run leaves behind.
    outcome = RunOutcome.STOPPED
    error: StreamErrorEvent | None = None
    try:
        result = await run_producer(
            redis_client,
            chat.id,
            chat.user_id,
            run.events,
            MessagesRepository(),
            run.parent_id,
        )
        outcome, error = result.outcome, result.error
        return result
    finally:
        if chat.scheduled_run_id is not None:
            await ScheduledTaskRunsRepository().settle_waiting(
                chat.id, outcome, error["message"] if error is not None else None
            )
            await publish_scheduled_tasks_changed(redis_client, chat.user_id)


class StreamChatHandler:
    def __init__(
        self,
        request: Request,
        chat_id: str,
        auto_start: bool,
        local_folder: LocalFolder | None,
    ) -> None:
        self.request = request
        self.chat_id = chat_id
        self.auto_start = auto_start
        self.local_folder = local_folder

    async def handle(self) -> StreamingResponse:
        """Stream AI response for a chat thread using Server-Sent Events"""
        request = self.request
        chat_id = self.chat_id
        state: AppState = request.app.state

        if not state.searcher_tool:
            raise HTTPException(status_code=500, detail="Searcher tool not initialized")

        chats_repo = ChatsRepository()
        chat = await chats_repo.get(chat_id)
        if not chat:
            raise HTTPException(status_code=404, detail="Chat thread not found")

        chat, routed = await route_if_needed(state, chat)
        llm_provider = await _resolve_llm_provider(state, chat)
        redis_client = state.redis_client

        # Reconnect/resume fast path
        last_event_id = request.headers.get(
            "last-event-id"
        ) or request.query_params.get("last_event_id")
        if redis_client is not None:
            run_active = await redis_client.exists(run_lock_key(chat_id))
            if run_active:
                return StreamingResponse(
                    consume_run(redis_client, chat_id, last_event_id or "0"),
                    media_type="text/event-stream",
                    headers=SSE_HEADERS,
                )

            if last_event_id is not None:
                if await redis_client.exists(stream_key(chat_id)):
                    return StreamingResponse(
                        consume_run(redis_client, chat_id, last_event_id),
                        media_type="text/event-stream",
                        headers=SSE_HEADERS,
                    )

                async def _not_resumable_response():
                    yield "event: not_resumable\ndata: \n\n"

                return StreamingResponse(
                    _not_resumable_response(),
                    media_type="text/event-stream",
                    headers=SSE_HEADERS,
                )

        run = await prepare_run(
            state,
            chat,
            llm_provider,
            routed=routed,
            auto_start=self.auto_start,
            local_folder=self.local_folder,
        )
        if run is None:

            async def empty_generator():
                yield end_of_stream(
                    EndOfStreamReason.NO_NEW_MESSAGE,
                    message="No new user message to process.",
                ).encode()

            return StreamingResponse(
                empty_generator(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
            )

        if redis_client is None:
            return StreamingResponse(
                persist_and_transform(
                    run.events, chat_id, MessagesRepository(), run.parent_id
                ),
                media_type="text/event-stream",
                headers=SSE_HEADERS,
            )

        started = await start_run(redis_client, run)
        return StreamingResponse(
            consume_run(
                redis_client,
                chat_id,
                "0" if started is not None else last_event_id or "0",
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )


# ---------------------------------------------------------------------------
# Route: stream chat
# ---------------------------------------------------------------------------


@router.get("/chat/{chat_id}/stream")
async def stream_chat(
    request: Request,
    chat_id: str = Path(..., description="Chat thread ID"),
    auto_start: bool = Query(
        False, description="Auto-inject initial message for agent chats"
    ),
    local_device_id: str | None = Query(
        None, description="The desktop device whose folder a new run works in"
    ),
    local_root_id: str | None = Query(
        None, description="The folder on that device, as the device announces it"
    ),
):
    if (local_device_id is None) != (local_root_id is None):
        raise HTTPException(
            status_code=400,
            detail="local_device_id and local_root_id go together",
        )
    local_folder = (
        LocalFolder(device_id=local_device_id, root_id=local_root_id)
        if local_device_id is not None and local_root_id is not None
        else None
    )
    return await StreamChatHandler(request, chat_id, auto_start, local_folder).handle()


# Route: cancel
# ---------------------------------------------------------------------------


@router.post("/chat/{chat_id}/cancel")
async def cancel_chat_stream(
    request: Request, chat_id: str = Path(..., description="Chat thread ID")
):
    redis_client = request.app.state.redis_client
    try:
        await redis_client.set(cancel_key(chat_id), "1", ex=_CANCEL_TTL)
    except Exception as e:
        logger.error(f"Failed to set cancel flag for chat {chat_id}: {e}")

    task = _run_tasks_by_chat.get(chat_id)
    if task is not None and not task.done():
        # Best-effort immediate stop for this worker. The Redis cancel flag above
        # is the cross-worker mechanism when Stop lands on a different process.
        task.cancel()

    return {"status": "cancelling"}


# ---------------------------------------------------------------------------
# Route: generate title
# ---------------------------------------------------------------------------


@router.post("/chat/{chat_id}/generate_title")
async def generate_chat_title(
    request: Request, chat_id: str = Path(..., description="Chat thread ID")
):
    logger.info(f"Generating title for chat: {chat_id}")

    try:
        chats_repo = ChatsRepository()
        chat = await chats_repo.get(chat_id)
        if not chat:
            raise HTTPException(status_code=404, detail="Chat thread not found")

        llm_provider = await _resolve_secondary_provider(request.app.state)

        if chat.title:
            logger.info(f"Chat already has a title: {chat.title}")
            return {"title": chat.title, "status": "existing"}

        messages_repo = MessagesRepository()
        chat_messages = await messages_repo.get_by_chat(chat_id)
        if not chat_messages:
            raise HTTPException(
                status_code=400, detail="Not enough messages to generate title"
            )

        conversation_text = ""
        for msg in chat_messages:
            role = msg.message.get("role", "unknown")
            if role != "user":
                continue
            content = msg.message.get("content")
            text = _extract_text_for_title(content)
            if text is not None:
                conversation_text = f"User: {text}\n"
                break

        if not conversation_text.strip():
            logger.info(
                "Skipping title generation; no user text found",
                extra={"chat_id": chat_id},
            )
            return {"status": "skipped", "reason": "no_user_text"}

        logger.info(f"Extracted conversation text ({len(conversation_text)} chars)")

        title_usage_ctx = UsageContext(
            user_id=chat.user_id,
            model_id=llm_provider.model_record_id,
            model_name=llm_provider.model_name,
            provider_type=llm_provider.provider.provider_type,
            purpose=UsagePurpose.TITLE_GENERATION,
            chat_id=chat_id,
        )
        try:
            await enforce_usage_gates(title_usage_ctx)
        except UsageDeniedError as e:
            logger.info(
                "Skipping title generation; usage denied: %s",
                e.decision.reason,
                extra={"chat_id": chat_id},
            )
            return {"status": "skipped", "reason": "usage_denied"}

        title_result = await generate_title_for_conversation(
            llm_provider.provider,
            llm_provider.model_name,
            conversation_text,
            chat_id,
        )
        title = title_result.title

        if title_result.usage is not None:
            track_usage(
                title_usage_ctx,
                input_tokens=title_result.usage.input_tokens,
                output_tokens=title_result.usage.output_tokens,
                cache_read_tokens=title_result.usage.cache_read_tokens,
                cache_creation_tokens=title_result.usage.cache_creation_tokens,
            )

        logger.info(f"Generated title: {title}")

        updated_chat = await chats_repo.update_title(chat_id, title)
        if not updated_chat:
            raise HTTPException(status_code=500, detail="Failed to update chat title")

        return {"title": title, "status": "generated"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Failed to generate title for chat {chat_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=500, detail=f"Failed to generate title: {str(e)}"
        )


# ---------------------------------------------------------------------------
# Route: download artifact
# ---------------------------------------------------------------------------


async def _stream_and_close(
    resp: httpx.Response, connection: AsyncExitStack[bool | None]
) -> AsyncIterator[bytes]:
    async with connection:
        async for chunk in resp.aiter_bytes():
            yield chunk


@router.get("/chat/{chat_id}/artifacts/{path:path}")
async def download_artifact(
    request: Request,
    chat_id: str = Path(..., description="Chat thread ID"),
    path: str = Path(..., description="Relative file path in the sandbox"),
    v: str | None = Query(
        None, description="Optional git SHA pinning the file version"
    ),
    preview: Literal["pdf"] | None = Query(
        None, description="Serve a PDF rendition of an Office document"
    ),
):
    try:
        params = {"chat_id": chat_id, "path": path}
        if v:
            params["version"] = v
        endpoint = "/files/preview-pdf" if preview == "pdf" else "/files/download"
        async with AsyncExitStack() as connection:
            # Office conversions can take a while on large decks.
            client = await connection.enter_async_context(
                httpx.AsyncClient(timeout=120.0 if preview else 30.0)
            )
            resp = await connection.enter_async_context(
                client.stream("GET", f"{SANDBOX_URL}{endpoint}", params=params)
            )

            if resp.status_code == 404:
                raise HTTPException(status_code=404, detail="Artifact not found")

            resp.raise_for_status()

            content_type = resp.headers.get("content-type")
            if not content_type:
                raise HTTPException(
                    status_code=502,
                    detail="Artifact response did not include a content type",
                )
            # Version-pinned responses never change, so browsers can cache them
            # indefinitely; unpinned URLs always serve the latest file content.
            cache_control = (
                "private, max-age=31536000, immutable" if v else "private, max-age=3600"
            )
            headers = {
                "Cache-Control": cache_control,
                # Artifact bytes may be read by sandboxed iframe previews
                # (unique origin), so allow cross-origin reads.
                "Access-Control-Allow-Origin": "*",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
            if content_type.lower().startswith("text/html"):
                headers["Content-Security-Policy"] = (
                    "default-src 'none'; base-uri 'none'; "
                    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "img-src 'none' data: blob:; font-src 'none'; connect-src 'none'; "
                    "media-src 'none'; object-src 'none'; form-action 'none'; "
                    "frame-ancestors 'self'; navigate-to 'none'; "
                    "sandbox allow-scripts allow-downloads"
                )
            return StreamingResponse(
                _stream_and_close(resp, connection.pop_all()),
                media_type=content_type,
                headers=headers,
            )
    except HTTPException:
        raise
    except httpx.HTTPStatusError as e:
        logger.error(f"Sandbox artifact download failed: {e}")
        raise HTTPException(
            status_code=502, detail="Failed to fetch artifact from sandbox"
        )
    except Exception as e:
        logger.error(f"Artifact download error: {e}")
        raise HTTPException(status_code=500, detail="Internal error fetching artifact")


# Re-exports for backward compatibility with tests.
# The canonical homes are in ``services/ai/streaming/``.
from streaming.persist import (
    partial_assistant_message as _partial_assistant_message,
)  # noqa: E402, F401
from streaming.run import _run_tasks_by_chat  # noqa: E402, F401
