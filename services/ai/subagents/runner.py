"""Runs one sub-agent on the chat's agent loop (``stream_generator``).

The loop yields the same SSE frames it yields for a chat. A sub-agent's frames
never reach the client: the runner reads them to build the sub-agent's
transcript, its progress steps and its outcome.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from typing import cast

from anthropic.types import (
    ContentBlockParam,
    MessageParam,
    SearchResultBlockParam,
    TextBlockParam,
    ToolParam,
    ToolResultBlockParam,
    ToolUseBlockParam,
)

from config import (
    SUBAGENT_MAX_ITERATIONS,
    SUBAGENT_MAX_REPORT_WORDS,
    SUBAGENT_TIMEOUT_SECONDS,
)
from db.models import ChatErrorKind
from db.tool_approvals import ToolApprovalsRepository
from provider_cache import ResolvedModel
from services.compaction import ConversationCompactor
from services.usage import UsagePurpose
from streaming.generate import stream_generator
from streaming.persist import EndOfStreamReason, sse_event_data, sse_event_type
from streaming.run import is_run_cancelled
from subagents.models import (
    DELEGATE_TOOL_NAME,
    SubagentOutcome,
    SubagentRun,
    SubagentStatus,
)
from subagents.repository import SubagentRunsRepository
from tools import (
    ConnectorToolHandler,
    ToolContext,
    ToolHandler,
    ToolRegistry,
    ToolResult,
)
from tools.turn_builder import build_turn_tools

logger = logging.getLogger(__name__)

MAX_CITED_RESULTS = 20
_SUMMARY_CHARS = 160
_SUMMARY_INPUT_KEYS = ("query", "q", "url", "document_id", "path", "tool_name", "name")

NEEDS_USER_ERROR = (
    "This action needs the user's approval or a new connection, which can't "
    "happen inside a sub-agent yet. It was not run. Mention it in your report "
    "so the main assistant can do it with the user."
)

StepEmitter = Callable[[dict[str, object]], None]


@dataclass
class SubagentToolset:
    """The tools of one sub-agent, built fresh for it with its own set of
    loaded connector tools."""

    registry: ToolRegistry
    always_on_handlers: list[ToolHandler]
    connector_handler: ConnectorToolHandler | None
    loaded_tools: set[str]

    def turn_tools(self, allowed_tools: set[str] | None) -> list[ToolParam]:
        tools = build_turn_tools(
            self.always_on_handlers, self.connector_handler, self.loaded_tools
        )
        return [
            tool
            for tool in tools
            if tool["name"] != DELEGATE_TOOL_NAME
            and (allowed_tools is None or tool["name"] in allowed_tools)
        ]


class _SubagentToolList:
    """Stands in for the loop's always-on handlers so that each turn offers
    only the sub-agent's tools: never `delegate`, and only the allowlist when
    one was given."""

    def __init__(self, toolset: SubagentToolset, allowed_tools: set[str] | None):
        self._toolset = toolset
        self._allowed_tools = allowed_tools

    def get_tools(self) -> list[ToolParam]:
        return self._toolset.turn_tools(self._allowed_tools)

    def can_handle(self, tool_name: str) -> bool:
        return False

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        raise NotImplementedError("Tool calls run through _SubagentToolRegistry")


class _SubagentToolRegistry(ToolRegistry):
    """The sub-agent's tools as the loop runs them. Tools that need the user's
    approval or a new connection return an error, because a sub-agent can't
    stop and wait for the user yet."""

    def __init__(
        self, toolset: SubagentToolset, allowed_tools: set[str] | None
    ) -> None:
        super().__init__()
        self._toolset = toolset
        self._allowed_tools = allowed_tools

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def check_oauth_required(self, tool_name, tool_input, context):
        return None

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        available = {
            tool["name"] for tool in self._toolset.turn_tools(self._allowed_tools)
        }
        if tool_name not in available:
            return _error_result(f"Tool {tool_name} is not available to you.")
        inner = self._toolset.registry
        if inner.requires_approval(tool_name):
            return _error_result(NEEDS_USER_ERROR)
        if await inner.check_oauth_required(tool_name, tool_input, context):
            return _error_result(NEEDS_USER_ERROR)
        result = await inner.execute(tool_name, tool_input, context)
        if result.oauth_required is not None:
            return _error_result(NEEDS_USER_ERROR)
        return result


@dataclass
class _CallTokens:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class _RunState:
    transcript: list[MessageParam]
    calls: list[_CallTokens] = field(default_factory=list)
    search_results: dict[str, SearchResultBlockParam] = field(default_factory=dict)
    completed: bool = False
    status: SubagentStatus | None = None
    error: str | None = None

    @property
    def input_tokens(self) -> int:
        return sum(call.input_tokens for call in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(call.output_tokens for call in self.calls)


class SubagentRunner:
    def __init__(
        self,
        *,
        run: SubagentRun,
        model: ResolvedModel,
        toolset: SubagentToolset,
        allowed_tools: set[str] | None,
        system_prompt: str,
        tool_context: ToolContext,
        chat_user_id: str,
        emit_step: StepEmitter,
        runs_repo: SubagentRunsRepository,
        compactor: ConversationCompactor,
        approvals_repo: ToolApprovalsRepository,
        redis_client: object | None,
    ) -> None:
        self.run = run
        self.model = model
        self.toolset = toolset
        self.allowed_tools = allowed_tools
        self.system_prompt = system_prompt
        self.tool_context = tool_context
        self.chat_user_id = chat_user_id
        self.emit_step = emit_step
        self.runs_repo = runs_repo
        self.compactor = compactor
        self.approvals_repo = approvals_repo
        self.redis_client = redis_client

    async def execute(self) -> SubagentOutcome:
        state = _RunState(
            transcript=[{"role": "user", "content": self.run.instructions}]
        )
        try:
            async with asyncio.timeout(SUBAGENT_TIMEOUT_SECONDS):
                await self._run_loop(state)
        except TimeoutError:
            state.status = SubagentStatus.PARTIAL
            state.error = (
                f"Stopped at the time limit of {SUBAGENT_TIMEOUT_SECONDS} seconds."
            )
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            state.status = SubagentStatus.STOPPED
            state.error = "Stopped by the user."
        except Exception as unexpected:
            logger.exception("Sub-agent %s failed", self.run.id)
            state.status = SubagentStatus.FAILED
            state.error = f"Unexpected error: {unexpected}"

        if (
            state.status is None
            and self.redis_client is not None
            and await is_run_cancelled(self.redis_client, self.run.chat_id)
        ):
            state.status = SubagentStatus.STOPPED
            state.error = "Stopped by the user."
        report = _truncate_words(
            _latest_text(state.transcript), SUBAGENT_MAX_REPORT_WORDS
        )
        status = state.status
        error = state.error
        if status is None:
            if state.completed and report is not None:
                status = SubagentStatus.COMPLETED
            else:
                status = SubagentStatus.FAILED
                error = "The sub-agent finished without writing a report."

        await asyncio.shield(
            self.runs_repo.finish(
                self.run.id,
                status=status,
                transcript=state.transcript,
                report=report,
                error=error,
                input_tokens=state.input_tokens,
                output_tokens=state.output_tokens,
            )
        )
        return SubagentOutcome(
            run_id=self.run.id,
            title=self.run.title,
            model_name=self.model.model_name,
            status=status,
            report=report,
            error=error,
            cited_results=_cited_results(state),
        )

    async def _run_loop(self, state: _RunState) -> None:
        provider = self.model.provider
        context = self.tool_context
        model_context = await provider.get_context_window_tokens()
        summarizer_context = (
            await self.compactor.llm_provider.get_context_window_tokens()
        )
        frames = stream_generator(
            self.run.chat_id,
            self.redis_client,
            list(state.transcript),
            provider,
            self.chat_user_id,
            tool_user_id=context.user_id,
            user_email=context.user_email,
            user_groups=context.user_groups,
            user_configuration=context.user_configuration,
            tool_skip_perm=context.skip_permission_check,
            system_prompt=self.system_prompt,
            registry=_SubagentToolRegistry(self.toolset, self.allowed_tools),
            always_on_handlers=[_SubagentToolList(self.toolset, self.allowed_tools)],
            connector_handler=None,
            loaded_toolsets=self.toolset.loaded_tools,
            compactor=self.compactor,
            summarizer_context_window_tokens=summarizer_context.tokens,
            model_context_window_tokens=model_context.tokens,
            approvals_repo=self.approvals_repo,
            original_user_query=self.run.instructions,
            model_record_id=self.model.model_record_id,
            model_name=self.model.model_name,
            max_iterations=SUBAGENT_MAX_ITERATIONS,
            accept_steering=False,
            usage_purpose=UsagePurpose.SUBAGENT,
            agent_run_id=self.run.id,
        )
        try:
            async for frame in frames:
                await self._handle_frame(state, frame)
        finally:
            await cast(AsyncGenerator[str, None], frames).aclose()

    async def _handle_frame(self, state: _RunState, frame: str) -> None:
        event_type = sse_event_type(frame)
        if event_type == "message":
            _count_tokens(state, json.loads(sse_event_data(frame)))
        elif event_type == "save_message":
            message = cast(MessageParam, json.loads(sse_event_data(frame)))
            state.transcript.append(message)
            if message["role"] == "assistant":
                self._emit_tool_calls(message)
            else:
                self._record_tool_results(state, message)
                await self.runs_repo.save_progress(
                    self.run.id,
                    transcript=state.transcript,
                    input_tokens=state.input_tokens,
                    output_tokens=state.output_tokens,
                )
        elif event_type == "save_error":
            partial = json.loads(sse_event_data(frame)).get("message")
            if partial and partial.get("content"):
                state.transcript.append(cast(MessageParam, partial))
        elif event_type == "stream_error":
            payload = json.loads(sse_event_data(frame))
            if payload.get("kind") == ChatErrorKind.ITERATION_LIMIT.value:
                state.status = SubagentStatus.PARTIAL
                state.error = f"Stopped at the step limit of {SUBAGENT_MAX_ITERATIONS}."
            elif payload.get("kind") == ChatErrorKind.OUTPUT_LIMIT.value:
                state.status = SubagentStatus.PARTIAL
                state.error = (
                    "Stopped because the response hit the model's output limit."
                )
            elif "usageDenied" in payload:
                state.status = SubagentStatus.FAILED
                state.error = f"Usage limit reached: {payload['message']}"
            else:
                state.status = SubagentStatus.FAILED
                state.error = payload["message"]
        elif event_type == "end_of_stream":
            reason = json.loads(sse_event_data(frame)).get("reason")
            state.completed = reason == EndOfStreamReason.COMPLETED.value

    def _emit_tool_calls(self, message: MessageParam) -> None:
        content = message["content"]
        if isinstance(content, str):
            return
        for block in cast(list[ContentBlockParam], content):
            if block["type"] != "tool_use":
                continue
            tool_call = cast(ToolUseBlockParam, block)
            self.emit_step(
                {
                    "kind": "tool_call",
                    "tool_use_id": tool_call["id"],
                    "tool_name": tool_call["name"],
                    "summary": _input_summary(tool_call),
                    "is_error": False,
                }
            )

    def _record_tool_results(self, state: _RunState, message: MessageParam) -> None:
        content = message["content"]
        if isinstance(content, str):
            return
        names = _tool_names_by_id(state.transcript)
        for block in cast(list[ContentBlockParam], content):
            if block["type"] != "tool_result":
                continue
            result = cast(ToolResultBlockParam, block)
            for item in _result_blocks(result):
                if item.get("type") == "search_result":
                    search_result = cast(SearchResultBlockParam, item)
                    state.search_results.setdefault(
                        search_result["source"], search_result
                    )
            self.emit_step(
                {
                    "kind": "tool_result",
                    "tool_use_id": result["tool_use_id"],
                    "tool_name": names.get(result["tool_use_id"]),
                    "summary": _result_summary(result),
                    "is_error": bool(result.get("is_error", False)),
                }
            )


def _count_tokens(state: _RunState, event: dict) -> None:
    """Mirrors ``UsageTracker``: input tokens arrive on message_start, output
    tokens (and sometimes a corrected input count) on message_delta."""
    if event.get("type") == "message_start":
        usage = event["message"]["usage"]
        state.calls.append(
            _CallTokens(
                input_tokens=usage.get("input_tokens") or 0,
                output_tokens=usage.get("output_tokens") or 0,
            )
        )
    elif event.get("type") == "message_delta" and state.calls:
        usage = event.get("usage") or {}
        if usage.get("input_tokens") is not None:
            state.calls[-1].input_tokens = usage["input_tokens"]
        if usage.get("output_tokens") is not None:
            state.calls[-1].output_tokens = usage["output_tokens"]


def _tool_names_by_id(transcript: list[MessageParam]) -> dict[str, str]:
    names: dict[str, str] = {}
    for message in transcript:
        content = message["content"]
        if message["role"] != "assistant" or isinstance(content, str):
            continue
        for block in cast(list[ContentBlockParam], content):
            if block["type"] == "tool_use":
                tool_call = cast(ToolUseBlockParam, block)
                names[tool_call["id"]] = tool_call["name"]
    return names


def _result_blocks(result: ToolResultBlockParam) -> list[dict]:
    content = result.get("content")
    if content is None or isinstance(content, str):
        return []
    return [cast(dict, block) for block in content]


def _report_message(transcript: list[MessageParam]) -> MessageParam | None:
    for message in reversed(transcript):
        content = message["content"]
        if message["role"] != "assistant" or isinstance(content, str):
            continue
        if _joined_text(cast(list[ContentBlockParam], content)) is not None:
            return message
    return None


def _latest_text(transcript: list[MessageParam]) -> str | None:
    message = _report_message(transcript)
    if message is None:
        return None
    return _joined_text(cast(list[ContentBlockParam], message["content"]))


def _cited_results(state: _RunState) -> list[SearchResultBlockParam]:
    """Search results the report cites, in the order it first cites them."""
    message = _report_message(state.transcript)
    if message is None:
        return []
    cited_sources: list[str] = []
    for block in cast(list[ContentBlockParam], message["content"]):
        if block["type"] != "text":
            continue
        for citation in cast(TextBlockParam, block).get("citations") or []:
            if citation["type"] != "search_result_location":
                continue
            source = citation["source"]
            if source in state.search_results and source not in cited_sources:
                cited_sources.append(source)
    return [state.search_results[source] for source in cited_sources][
        :MAX_CITED_RESULTS
    ]


def _joined_text(blocks: list[ContentBlockParam]) -> str | None:
    text = "".join(
        cast(TextBlockParam, block)["text"]
        for block in blocks
        if block["type"] == "text"
    ).strip()
    return text or None


def _truncate_words(text: str | None, max_words: int) -> str | None:
    if text is None:
        return None
    words = text.split(" ")
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]) + " … [report truncated]"


def _error_result(message: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": message}], is_error=True)


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= _SUMMARY_CHARS:
        return text
    return text[: _SUMMARY_CHARS - 1] + "…"


def _input_summary(tool_call: ToolUseBlockParam) -> str:
    tool_input = tool_call["input"]
    if isinstance(tool_input, dict):
        for key in _SUMMARY_INPUT_KEYS:
            value = tool_input.get(key)
            if isinstance(value, str) and value.strip():
                return _shorten(value)
        return _shorten(json.dumps(tool_input))
    return _shorten(str(tool_input))


def _result_summary(result: ToolResultBlockParam) -> str:
    content = result.get("content")
    if isinstance(content, str):
        return _shorten(content)
    blocks = _result_blocks(result)
    search_results = sum(1 for block in blocks if block.get("type") == "search_result")
    if search_results:
        return f"{search_results} result{'s' if search_results != 1 else ''}"
    for block in blocks:
        if block.get("type") == "text":
            return _shorten(cast(str, block["text"]))
    return ""
