from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from approvals.reviewer import ApprovalReviewer
from db.model_providers import ModelRecord
from db.models import Source, UserConfiguration
from db.tool_approvals import ToolApprovalsRepository
from provider_cache import ResolvedModel
from services.compaction import ConversationCompactor
from subagents.repository import SubagentRunsRepository
from subagents.runner import SubagentToolset
from tools.connector_handler import ToolsetSummary


@dataclass
class BuiltSubagentTools:
    toolset: SubagentToolset
    sources: list[Source]
    toolsets: list[ToolsetSummary]


@dataclass
class DelegateDependencies:
    """Everything the sub-agent tools need from the chat that calls them."""

    chat_id: str
    chat_user_id: str
    chat_model: ResolvedModel
    enabled_models: list[ModelRecord]
    resolve_model: Callable[[str], Awaitable[ResolvedModel | None]]
    build_tools: Callable[[set[str]], Awaitable[BuiltSubagentTools]]
    user_name: str | None
    user_email: str | None
    user_configuration: UserConfiguration | None
    include_web_search: bool
    include_fetch_web_page: bool
    redis_client: object | None
    runs_repo: SubagentRunsRepository
    compactor: ConversationCompactor
    approvals_repo: ToolApprovalsRepository
    approval_reviewer: ApprovalReviewer
