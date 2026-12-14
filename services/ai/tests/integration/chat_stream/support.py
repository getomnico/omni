"""Shared helpers for the chat stream integration tests."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import routers.chat as chat_module
from db.models import Source
from db.tool_approvals import (
    ToolApprovalsRepository,
    ToolApprovalStatus,
    ToolApprovalType,
)
from routers import chat_router
from state import AppState
from tools import ToolRegistry, ToolResult
from tools.searcher_tool import SearcherTool


_FAST_LOCK_TTL = 30  # seconds (was 300)


_FAST_HEARTBEAT_MS = 1000  # ms (was 15000)


_FAST_TTL = 10  # stream TTL seconds (was 300)


def _build_chat_app(
    llm_provider,
    redis_client,
    model_id: str,
) -> FastAPI:
    """Build a minimal test FastAPI app wired to the real Redis client."""
    app = FastAPI()
    app.state = AppState()
    from provider_cache import ResolvedModel

    async def _resolve_for_model(mid: str):
        return ResolvedModel(provider=llm_provider, model_record_id=mid, model_name=mid)

    async def _resolve_default():
        return ResolvedModel(
            provider=llm_provider, model_record_id=model_id, model_name=model_id
        )

    async def _resolve_secondary_or_default():
        return ResolvedModel(
            provider=llm_provider, model_record_id=model_id, model_name=model_id
        )

    app.state.provider_cache.resolve_for_model = _resolve_for_model
    app.state.provider_cache.resolve_default = _resolve_default
    app.state.provider_cache.resolve_secondary_or_default = (
        _resolve_secondary_or_default
    )
    app.state.searcher_tool = SearcherTool()
    app.state.content_storage = None
    app.state.redis_client = redis_client
    app.state.memory_provider = None
    app.include_router(chat_router)
    return app


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _mention_block(document_id: str, title: str = "Test Doc") -> dict:
    """Build an omni_mention content block referencing a document."""
    return {
        "type": "document",
        "source": {
            "type": "omni_mention",
            "document_id": document_id,
            "title": title,
        },
    }


class ScriptedActionHandler:
    def __init__(
        self,
        *,
        requires_approval: bool,
        results: list[ToolResult],
        tool_name: str = "gmail__send_email",
    ) -> None:
        self.tool_name = tool_name
        self._requires_approval = requires_approval
        self._results = results
        self.executions: list[dict] = []

    def get_tools(self):
        return [
            {
                "name": self.tool_name,
                "description": "Test connector action",
                "input_schema": {"type": "object", "properties": {}},
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == self.tool_name

    def requires_approval(self, tool_name: str) -> bool:
        return self._requires_approval and self.can_handle(tool_name)

    async def execute(self, tool_name: str, tool_input: dict, _context) -> ToolResult:
        self.executions.append(tool_input)
        result_index = min(len(self.executions) - 1, len(self._results) - 1)
        return self._results[result_index]


class MultiActionHandler:
    def __init__(self, tool_names: set[str], approval_tool_names: set[str]) -> None:
        self.tool_names = tool_names
        self.approval_tool_names = approval_tool_names
        self.executions: list[str] = []

    def get_tools(self):
        return [
            {
                "name": tool_name,
                "description": "Test connector action",
                "input_schema": {"type": "object", "properties": {}},
            }
            for tool_name in sorted(self.tool_names)
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in self.tool_names

    def requires_approval(self, tool_name: str) -> bool:
        return tool_name in self.approval_tool_names

    async def execute(self, tool_name: str, _tool_input: dict, _context) -> ToolResult:
        self.executions.append(tool_name)
        return ToolResult(content=[{"type": "text", "text": f"{tool_name} completed"}])


def _install_scripted_registry(monkeypatch, handler) -> None:
    registry = ToolRegistry()
    registry.register(handler)

    async def build_registry(*_args, **_kwargs):
        return chat_module.RegistryResult(
            registry=registry,
            always_on_handlers=[handler],
            connector_handler=None,
            toolsets=[],
            builtin_toolsets=[],
            sources=[
                Source(
                    id="source-1",
                    name="Test source",
                    source_type="gmail",
                    is_active=True,
                    is_deleted=False,
                )
            ],
            search_operators=[],
            sources_fetch_succeeded=True,
        )

    monkeypatch.setattr(chat_module, "_build_registry", build_registry)


async def _interventions(
    chat_id: str,
    approval_type: ToolApprovalType,
    statuses: set[ToolApprovalStatus],
):
    return await ToolApprovalsRepository().list_for_chat(
        chat_id=chat_id,
        approval_type=approval_type,
        statuses=statuses,
    )
