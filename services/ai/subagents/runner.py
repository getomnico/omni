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
    ToolParam,
    ToolResultBlockParam,
    ToolUseBlockParam,
)

from approvals.reviewer import ApprovalReviewer
from config import (
    SUBAGENT_MAX_ITERATIONS,
    SUBAGENT_MAX_MESSAGE_CHARS,
    SUBAGENT_MAX_REPORT_WORDS,
    SUBAGENT_TIMEOUT_SECONDS,
)
from db.models import ChatErrorKind
from db.tool_approvals import (
    ToolApproval,
    ToolApprovalsRepository,
    ToolApprovalStatus,
)
from provider_cache import ResolvedModel
from services.compaction import ConversationCompactor
from services.usage import UsagePurpose
from streaming.generate import stream_generator
from streaming.persist import EndOfStreamReason, sse_event_data, sse_event_type
from streaming.run import is_run_cancelled
from subagents.channel import MainAgentChannel, MainAgentToolHandler
from subagents.models import (
    MESSAGE_MAIN_AGENT_TOOL_NAME,
    SUBAGENT_TOOL_NAMES,
    SubagentOutcome,
    SubagentRun,
    SubagentStatus,
)
from subagents.repository import SubagentRunsRepository
from subagents.results import cited_results, latest_text
from tools import (
    ConnectorToolHandler,
    ToolContext,
    ToolHandler,
    ToolRegistry,
    ToolResult,
)
from tools.ask_user_handler import TOOL_NAME as ASK_USER_TOOL_NAME
from tools.meta_handler import LOADER_TOOL_NAMES
from tools.registry import ToolCallSource
from tools.toolsets import Toolset
from tools.turn_builder import build_turn_tools

logger = logging.getLogger(__name__)

_SUMMARY_CHARS = 160
_SUMMARY_INPUT_KEYS = ("query", "q", "url", "document_id", "path", "tool_name", "name")

StepEmitter = Callable[[dict[str, object]], None]


@dataclass
class SubagentToolset:
    """The tools of one sub-agent, built fresh for it with its own set of
    loaded connector tools."""

    registry: ToolRegistry
    always_on_handlers: list[ToolHandler]
    connector_handler: ConnectorToolHandler | None
    loaded_tools: set[str]

    @property
    def builtin_toolsets(self) -> list[Toolset]:
        return [h for h in self.always_on_handlers if isinstance(h, Toolset)]

    def turn_tools(self, allowed_tools: set[str] | None) -> list[ToolParam]:
        tools = build_turn_tools(
            self.always_on_handlers, self.connector_handler, self.loaded_tools
        )
        # Giving a sub-agent a loader means letting it use what it loads,
        # since the parent can't know connector tool names in advance.
        # Built-in toolset tools the parent names are loaded up front, as
        # connector tools are.
        may_load = allowed_tools is not None and not allowed_tools.isdisjoint(
            LOADER_TOOL_NAMES
        )
        return [
            tool
            for tool in tools
            if tool["name"] not in SUBAGENT_TOOL_NAMES
            # Sub-agents report to the main agent, which is the one that asks.
            and tool["name"] != ASK_USER_TOOL_NAME
            and (
                allowed_tools is None
                or tool["name"] in allowed_tools
                or (may_load and tool["name"] in self.loaded_tools)
            )
        ]


class _SubagentToolList:
    """Stands in for the loop's always-on handlers so that each turn offers
    only the sub-agent's tools: never the main agent's sub-agent tools, only
    the allowlist when one was given, and always the tools for talking to the
    main agent."""

    def __init__(
        self,
        toolset: SubagentToolset,
        allowed_tools: set[str] | None,
        main_agent_tools: MainAgentToolHandler,
    ):
        self._toolset = toolset
        self._allowed_tools = allowed_tools
        self._main_agent_tools = main_agent_tools

    def get_tools(self) -> list[ToolParam]:
        return [
            *self._toolset.turn_tools(self._allowed_tools),
            *self._main_agent_tools.get_tools(),
        ]

    def can_handle(self, tool_name: str) -> bool:
        return False

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        raise NotImplementedError("Tool calls run through _SubagentToolRegistry")


class _SubagentToolRegistry(ToolRegistry):
    """The sub-agent's tools as the loop runs them: only the ones offered to
    it. Approvals and connections go through the loop as in a chat, which
    pauses the sub-agent until the user answers."""

    def __init__(
        self,
        toolset: SubagentToolset,
        allowed_tools: set[str] | None,
        main_agent_tools: MainAgentToolHandler,
    ) -> None:
        super().__init__()
        self._toolset = toolset
        self._allowed_tools = allowed_tools
        self._main_agent_tools = main_agent_tools

    def _available(self, tool_name: str) -> bool:
        return tool_name in {
            tool["name"] for tool in self._toolset.turn_tools(self._allowed_tools)
        }

    def requires_approval(self, tool_name: str) -> bool:
        return self._available(tool_name) and self._toolset.registry.requires_approval(
            tool_name
        )

    def tool_call_source(self, tool_name: str) -> ToolCallSource | None:
        if not self._available(tool_name):
            return None
        return self._toolset.registry.tool_call_source(tool_name)

    async def check_oauth_required(self, tool_name, tool_input, context):
        if not self._available(tool_name):
            return None
        return await self._toolset.registry.check_oauth_required(
            tool_name, tool_input, context
        )

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if self._main_agent_tools.can_handle(tool_name):
            return await self._main_agent_tools.execute(tool_name, tool_input, context)
        if not self._available(tool_name):
            return _error_result(f"Tool {tool_name} is not available to you.")
        return await self._toolset.registry.execute(tool_name, tool_input, context)


@dataclass
class _CallTokens:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class _RunState:
    transcript: list[MessageParam]
    base_input_tokens: int = 0
    base_output_tokens: int = 0
    calls: list[_CallTokens] = field(default_factory=list)
    completed: bool = False
    paused: bool = False
    status: SubagentStatus | None = None
    error: str | None = None

    @property
    def input_tokens(self) -> int:
        return self.base_input_tokens + sum(call.input_tokens for call in self.calls)

    @property
    def output_tokens(self) -> int:
        return self.base_output_tokens + sum(call.output_tokens for call in self.calls)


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
        channel: MainAgentChannel,
        pending_interventions: list[ToolApproval] | None = None,
        approval_reviewer: ApprovalReviewer,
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
        self.channel = channel
        self.pending_interventions = pending_interventions
        self.approval_reviewer = approval_reviewer

    async def execute(self) -> SubagentOutcome:
        """Run the sub-agent, or continue a paused one from its stored
        transcript with the user's decisions in ``pending_interventions``."""
        state = _RunState(
            transcript=list(self.run.transcript)
            or [{"role": "user", "content": self.run.instructions}],
            base_input_tokens=self.run.input_tokens,
            base_output_tokens=self.run.output_tokens,
        )
        try:
            async with asyncio.timeout(SUBAGENT_TIMEOUT_SECONDS) as deadline:

                def extend_deadline(seconds: float) -> None:
                    when = deadline.when()
                    if when is not None:
                        deadline.reschedule(when + seconds)

                self.channel.on_waited = extend_deadline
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
        if state.status is None and state.paused:
            return await self._pause(state)
        report = _truncate_words(
            latest_text(state.transcript), SUBAGENT_MAX_REPORT_WORDS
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
            cited_results=cited_results(state.transcript),
            pending_approvals=[],
        )

    async def _pause(self, state: _RunState) -> SubagentOutcome:
        await asyncio.shield(
            self.runs_repo.pause(
                self.run.id,
                transcript=state.transcript,
                input_tokens=state.input_tokens,
                output_tokens=state.output_tokens,
            )
        )
        pending = await self.approvals_repo.list_for_run(
            self.run.id, {ToolApprovalStatus.PENDING}
        )
        return SubagentOutcome(
            run_id=self.run.id,
            title=self.run.title,
            model_name=self.model.model_name,
            status=SubagentStatus.WAITING_FOR_APPROVAL,
            report=None,
            error=None,
            cited_results=[],
            pending_approvals=pending,
        )

    async def _run_loop(self, state: _RunState) -> None:
        provider = self.model.provider
        context = self.tool_context
        model_context = await provider.get_context_window_tokens()
        summarizer_context = (
            await self.compactor.llm_provider.get_context_window_tokens()
        )
        main_agent_tools = MainAgentToolHandler(self.channel)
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
            project_id=context.project_id,
            tool_skip_perm=context.skip_permission_check,
            system_prompt=self.system_prompt,
            registry=_SubagentToolRegistry(
                self.toolset, self.allowed_tools, main_agent_tools
            ),
            always_on_handlers=[
                _SubagentToolList(self.toolset, self.allowed_tools, main_agent_tools)
            ],
            connector_handler=None,
            loaded_toolsets=self.toolset.loaded_tools,
            compactor=self.compactor,
            summarizer_context_window_tokens=summarizer_context.tokens,
            model_context_window_tokens=model_context.tokens,
            approvals_repo=self.approvals_repo,
            pending_interventions=self.pending_interventions,
            original_user_query=self.run.instructions,
            model_record_id=self.model.model_record_id,
            model_name=self.model.model_name,
            max_iterations=SUBAGENT_MAX_ITERATIONS,
            accept_steering=False,
            usage_purpose=UsagePurpose.SUBAGENT,
            agent_run_id=self.run.id,
            inbox=self.channel.inbox_messages,
            approval_reviewer=self.approval_reviewer,
        )
        try:
            async for frame in frames:
                await self._handle_frame(state, frame)
        finally:
            await cast(AsyncGenerator[str, None], frames).aclose()

    async def _handle_frame(self, state: _RunState, frame: str) -> None:
        event_type = sse_event_type(frame)
        if event_type == "message":
            # Tool results arrive as message frames too, and can be large;
            # only the two usage events need parsing.
            data = sse_event_data(frame)
            if _USAGE_EVENT_MARKERS[0] in data or _USAGE_EVENT_MARKERS[1] in data:
                _count_tokens(state, json.loads(data))
        elif event_type == "save_message":
            message = cast(MessageParam, json.loads(sse_event_data(frame)))
            state.transcript.append(message)
            if message["role"] == "assistant":
                self._emit_tool_calls(message)
            else:
                self._emit_tool_results(state, message)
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
            state.paused = reason in (
                EndOfStreamReason.APPROVAL_REQUIRED.value,
                EndOfStreamReason.OAUTH_REQUIRED.value,
            )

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

    def _emit_tool_results(self, state: _RunState, message: MessageParam) -> None:
        content = message["content"]
        if isinstance(content, str):
            return
        names = _tool_names_by_id(state.transcript)
        for block in cast(list[ContentBlockParam], content):
            if block["type"] != "tool_result":
                continue
            result = cast(ToolResultBlockParam, block)
            self.emit_step(
                {
                    "kind": "tool_result",
                    "tool_use_id": result["tool_use_id"],
                    "tool_name": names.get(result["tool_use_id"]),
                    "summary": _result_summary(result),
                    "is_error": bool(result.get("is_error", False)),
                }
            )


_USAGE_EVENT_MARKERS = ('"message_start"', '"message_delta"')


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
    if tool_call["name"] == MESSAGE_MAIN_AGENT_TOOL_NAME and isinstance(
        tool_input, dict
    ):
        # The chat shows a sub-agent's message in full, not as a summary.
        text = tool_input.get("text")
        if isinstance(text, str):
            return text[:SUBAGENT_MAX_MESSAGE_CHARS]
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
