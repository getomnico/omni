"""The agent loop of one sub-agent.

Much smaller than the chat loop in ``streaming/generate.py``: no steering,
compaction or resumable approvals. It calls the model, runs the tools it asks
for, and repeats until the model writes its report or a limit is hit.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import cast

from anthropic.types import (
    ContentBlockParam,
    MessageParam,
    RedactedThinkingBlockParam,
    SearchResultBlockParam,
    TextBlockParam,
    TextCitationParam,
    ThinkingBlockParam,
    ToolParam,
    ToolResultBlockParam,
    ToolUseBlockParam,
)
from anthropic.types.message_stream_event import MessageStreamEvent

from config import (
    SUBAGENT_MAX_ITERATIONS,
    SUBAGENT_MAX_REPORT_WORDS,
    SUBAGENT_TIMEOUT_SECONDS,
)
from extensions import UsageDeniedError, enforce_usage_gates
from prompts import with_message_context
from provider_cache import ResolvedModel
from providers import ProviderError
from services.citations import (
    CITATION_INSTRUCTION,
    CitableRef,
    CitationProcessor,
    CitationStreamProcessor,
)
from services.compaction import ConversationCompactor
from services.usage import UsageContext, UsagePurpose, UsageTracker
from streaming.generate import copy_provider_extras
from streaming.persist import parse_tool_call_inputs
from subagents.models import (
    DELEGATE_TOOL_NAME,
    SubagentOutcome,
    SubagentRun,
    SubagentStatus,
)
from subagents.repository import SubagentRunsRepository
from tools import ConnectorToolHandler, ToolContext, ToolHandler, ToolRegistry
from tools.turn_builder import build_turn_tools
from utils.async_iterators import ClosableAsyncIterator

logger = logging.getLogger(__name__)

MAX_CITED_RESULTS = 20
_SUMMARY_CHARS = 160
_SUMMARY_INPUT_KEYS = ("query", "q", "url", "document_id", "path", "tool_name", "name")

NEEDS_USER_ERROR = (
    "This action needs the user's approval or a new connection, which can't "
    "happen inside a sub-agent yet. It was not run. Mention it in your report "
    "so the main assistant can do it with the user."
)
STEP_LIMIT_NOTE = (
    "You have reached your step limit. Don't call any more tools. Write your "
    "report now with what you have found so far."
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


@dataclass
class _CollectedResponse:
    blocks: list[ContentBlockParam] = field(default_factory=list)
    hit_output_limit: bool = False


class _ReportCutShort(Exception):
    def __init__(self, status: SubagentStatus, error: str) -> None:
        super().__init__(error)
        self.status = status
        self.error = error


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
    ) -> None:
        self.run = run
        self.model = model
        self.toolset = toolset
        self.allowed_tools = allowed_tools
        self.system_prompt = system_prompt
        self.tool_context = dataclasses.replace(
            tool_context,
            original_user_query=run.instructions,
            tool_call_id=None,
            emit_progress=None,
        )
        self.chat_user_id = chat_user_id
        self.emit_step = emit_step
        self.runs_repo = runs_repo
        self.transcript: list[MessageParam] = [
            {"role": "user", "content": run.instructions}
        ]
        self.input_tokens = 0
        self.output_tokens = 0
        self.latest_text: str | None = None
        self.search_results: dict[str, SearchResultBlockParam] = {}
        self._compactor = ConversationCompactor(
            llm_provider=model.provider, model_name=model.model_name
        )
        self._context_window_tokens: int | None = None

    async def execute(self) -> SubagentOutcome:
        status = SubagentStatus.DONE
        error: str | None = None
        report: str | None = None
        try:
            async with asyncio.timeout(SUBAGENT_TIMEOUT_SECONDS):
                report = await self._loop()
        except _ReportCutShort as cut_short:
            status, error = cut_short.status, cut_short.error
        except TimeoutError:
            status = SubagentStatus.PARTIAL
            error = f"Stopped at the time limit of {SUBAGENT_TIMEOUT_SECONDS} seconds."
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            status = SubagentStatus.STOPPED
            error = "Stopped by the user."
        except UsageDeniedError as denied:
            status = SubagentStatus.FAILED
            error = f"Usage limit reached: {denied}"
        except ProviderError as provider_error:
            if provider_error.is_context_overflow:
                status = SubagentStatus.PARTIAL
                error = "Stopped because the conversation outgrew the model's context window."
            else:
                status = SubagentStatus.FAILED
                error = f"Model error: {provider_error}"
        except Exception as unexpected:
            logger.exception("Sub-agent %s failed", self.run.id)
            status = SubagentStatus.FAILED
            error = f"Unexpected error: {unexpected}"

        if report is None:
            report = self.latest_text
        report = _truncate_words(report, SUBAGENT_MAX_REPORT_WORDS)
        if status == SubagentStatus.DONE and report is None:
            status = SubagentStatus.FAILED
            error = "The sub-agent finished without writing a report."

        await asyncio.shield(
            self.runs_repo.finish(
                self.run.id,
                status=status,
                transcript=self.transcript,
                report=report,
                error=error,
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
            )
        )
        return SubagentOutcome(
            run_id=self.run.id,
            title=self.run.title,
            model_name=self.model.model_name,
            status=status,
            report=report,
            error=error,
            cited_results=self._cited_results(),
        )

    async def _loop(self) -> str | None:
        for iteration in range(1, SUBAGENT_MAX_ITERATIONS + 1):
            last_iteration = iteration == SUBAGENT_MAX_ITERATIONS
            if last_iteration and iteration > 1:
                self._append_step_limit_note()

            turn_tools = self._turn_tools()
            response = await self._call_model(turn_tools)
            assistant_message: MessageParam = {
                "role": "assistant",
                "content": response.blocks,
            }
            self.transcript.append(assistant_message)

            text = _joined_text(response.blocks)
            if text is not None:
                self.latest_text = text
            tool_calls = [
                cast(ToolUseBlockParam, block)
                for block in response.blocks
                if block["type"] == "tool_use"
            ]

            if response.hit_output_limit:
                raise _ReportCutShort(
                    SubagentStatus.PARTIAL,
                    "Stopped because the response hit the model's output limit.",
                )
            if not tool_calls:
                if last_iteration and iteration > 1:
                    raise _ReportCutShort(
                        SubagentStatus.PARTIAL,
                        f"Stopped at the step limit of {SUBAGENT_MAX_ITERATIONS}.",
                    )
                return text
            if last_iteration:
                raise _ReportCutShort(
                    SubagentStatus.PARTIAL,
                    f"Stopped at the step limit of {SUBAGENT_MAX_ITERATIONS}.",
                )

            available = {tool["name"] for tool in turn_tools}
            results = await self._run_tools(tool_calls, available)
            self.transcript.append({"role": "user", "content": results})
            await self.runs_repo.save_progress(
                self.run.id,
                transcript=self.transcript,
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
            )
        return None

    def _append_step_limit_note(self) -> None:
        last = self.transcript[-1]
        content = last["content"]
        if last["role"] == "user" and isinstance(content, list):
            last["content"] = [
                *content,
                TextBlockParam(type="text", text=STEP_LIMIT_NOTE),
            ]

    def _turn_tools(self) -> list[ToolParam]:
        tools = build_turn_tools(
            self.toolset.always_on_handlers,
            self.toolset.connector_handler,
            self.toolset.loaded_tools,
        )
        return [
            tool
            for tool in tools
            if tool["name"] != DELEGATE_TOOL_NAME
            and (self.allowed_tools is None or tool["name"] in self.allowed_tools)
        ]

    async def _call_model(self, turn_tools: list[ToolParam]) -> _CollectedResponse:
        provider = self.model.provider
        usage_ctx = UsageContext(
            user_id=self.chat_user_id,
            model_id=self.model.model_record_id,
            model_name=self.model.model_name,
            provider_type=provider.provider_type,
            purpose=UsagePurpose.SUBAGENT,
            chat_id=self.run.chat_id,
            subagent_run_id=self.run.id,
        )
        await enforce_usage_gates(usage_ctx)
        tracker = UsageTracker(usage_ctx)

        messages = with_message_context(self.transcript)
        system_prompt = self.system_prompt
        citable_index: dict[int, CitableRef] = {}
        if not provider.supports_citations:
            citable_index = CitationProcessor.build_citable_index(messages)
            if citable_index:
                messages = CitationProcessor.prepare_messages(messages, citable_index)
                system_prompt = system_prompt + CITATION_INSTRUCTION

        max_tokens: int | None = None
        if provider.requires_max_tokens:
            if self._context_window_tokens is None:
                self._context_window_tokens = (
                    await provider.get_context_window_tokens()
                ).tokens
            max_tokens = self._compactor.output_tokens_for_request(
                messages, turn_tools, system_prompt, self._context_window_tokens
            )

        raw_stream = provider.stream_response(
            prompt="",
            messages=cast(list, messages),
            tools=cast(list, turn_tools),
            max_tokens=max_tokens,
            system_prompt=system_prompt,
            model=self.model.model_name,
        )
        stream: AsyncIterator[MessageStreamEvent] = tracker.wrap_stream(raw_stream)
        if citable_index:
            stream = CitationStreamProcessor(citable_index).process(
                cast(ClosableAsyncIterator[MessageStreamEvent], stream)
            )
        try:
            return await _collect(stream, provider.PERSISTED_BLOCK_EXTRAS)
        finally:
            await _close(stream)
            tracker.save()
            self.input_tokens += tracker.input_tokens
            self.output_tokens += tracker.output_tokens

    async def _run_tools(
        self, tool_calls: list[ToolUseBlockParam], available: set[str]
    ) -> list[ToolResultBlockParam]:
        parse_errors = {
            error["tool_use_id"]: error for error in parse_tool_call_inputs(tool_calls)
        }
        results: list[ToolResultBlockParam] = []
        for tool_call in tool_calls:
            self.emit_step(
                {
                    "kind": "tool_call",
                    "tool_use_id": tool_call["id"],
                    "tool_name": tool_call["name"],
                    "summary": _input_summary(tool_call),
                    "is_error": False,
                }
            )
            result = parse_errors.get(tool_call["id"])
            if result is None:
                result = await self._run_tool(tool_call, available)
            results.append(result)
            self.emit_step(
                {
                    "kind": "tool_result",
                    "tool_use_id": tool_call["id"],
                    "tool_name": tool_call["name"],
                    "summary": _result_summary(result),
                    "is_error": bool(result.get("is_error", False)),
                }
            )
        return results

    async def _run_tool(
        self, tool_call: ToolUseBlockParam, available: set[str]
    ) -> ToolResultBlockParam:
        name = tool_call["name"]
        tool_input = cast(dict, tool_call["input"])
        registry = self.toolset.registry
        if name not in available:
            return _error_result(tool_call, f"Tool {name} is not available to you.")
        if registry.requires_approval(name):
            return _error_result(tool_call, NEEDS_USER_ERROR)
        if await registry.check_oauth_required(name, tool_input, self.tool_context):
            return _error_result(tool_call, NEEDS_USER_ERROR)

        result = await registry.execute(name, tool_input, self.tool_context)
        if result.oauth_required is not None:
            return _error_result(tool_call, NEEDS_USER_ERROR)
        for block in result.content:
            if isinstance(block, dict) and block.get("type") == "search_result":
                search_result = cast(SearchResultBlockParam, block)
                self.search_results.setdefault(search_result["source"], search_result)
        return ToolResultBlockParam(
            type="tool_result",
            tool_use_id=tool_call["id"],
            content=result.content,
            is_error=result.is_error,
        )

    def _cited_results(self) -> list[SearchResultBlockParam]:
        """Search results the report cites, in the order it first cites them."""
        report_message = next(
            (
                message
                for message in reversed(self.transcript)
                if message["role"] == "assistant"
                and not isinstance(message["content"], str)
                and _joined_text(cast(list[ContentBlockParam], message["content"]))
                is not None
            ),
            None,
        )
        if report_message is None:
            return []
        cited_sources: list[str] = []
        for block in cast(list[ContentBlockParam], report_message["content"]):
            if block["type"] != "text":
                continue
            for citation in cast(TextBlockParam, block).get("citations") or []:
                if citation["type"] != "search_result_location":
                    continue
                source = citation["source"]
                if source in self.search_results and source not in cited_sources:
                    cited_sources.append(source)
        return [self.search_results[source] for source in cited_sources][
            :MAX_CITED_RESULTS
        ]


async def _collect(
    stream: AsyncIterator[MessageStreamEvent], provider_extras: tuple[str, ...]
) -> _CollectedResponse:
    response = _CollectedResponse()
    blocks = response.blocks
    async for event in stream:
        if event.type == "content_block_start":
            block = event.content_block
            if block.type == "text":
                text_block = TextBlockParam(type="text", text=block.text)
                copy_provider_extras(block, cast(dict, text_block), provider_extras)
                blocks.append(text_block)
            elif block.type == "tool_use":
                # The input arrives as JSON text deltas and is parsed once
                # the response is complete.
                tool_block = cast(
                    ToolUseBlockParam,
                    {
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": "",
                    },
                )
                copy_provider_extras(block, cast(dict, tool_block), provider_extras)
                blocks.append(tool_block)
            elif block.type == "thinking":
                blocks.append(
                    ThinkingBlockParam(
                        type="thinking",
                        thinking=block.thinking,
                        signature=block.signature,
                    )
                )
            elif block.type == "redacted_thinking":
                blocks.append(
                    RedactedThinkingBlockParam(
                        type="redacted_thinking", data=block.data
                    )
                )
            else:
                blocks.append(cast(ContentBlockParam, dict(block)))
        elif event.type == "content_block_delta":
            if event.index >= len(blocks):
                raise ValueError(f"Delta for unknown content block index {event.index}")
            target = cast(dict, blocks[event.index])
            delta = event.delta
            if delta.type == "text_delta":
                target["text"] += delta.text
            elif delta.type == "input_json_delta":
                target["input"] += delta.partial_json
            elif delta.type == "thinking_delta":
                target["thinking"] += delta.thinking
            elif delta.type == "signature_delta":
                target["signature"] = delta.signature
            elif delta.type == "citations_delta":
                citations = cast(
                    list[TextCitationParam], target.setdefault("citations", [])
                )
                citations.append(CitationProcessor.convert_delta_to_param(delta))
        elif event.type == "message_delta":
            if event.delta.stop_reason == "max_tokens":
                response.hit_output_limit = True
        elif event.type == "message_stop":
            break
    return response


async def _close(stream: AsyncIterator[MessageStreamEvent]) -> None:
    aclose = getattr(stream, "aclose", None)
    if aclose is None:
        return
    try:
        await aclose()
    except Exception:
        logger.warning("Failed to close sub-agent provider stream", exc_info=True)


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


def _error_result(tool_call: ToolUseBlockParam, message: str) -> ToolResultBlockParam:
    return ToolResultBlockParam(
        type="tool_result",
        tool_use_id=tool_call["id"],
        content=[{"type": "text", "text": message}],
        is_error=True,
    )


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
    if content is None:
        return ""
    blocks = list(content)
    search_results = sum(1 for block in blocks if block.get("type") == "search_result")
    if search_results:
        return f"{search_results} result{'s' if search_results != 1 else ''}"
    for block in blocks:
        if block.get("type") == "text":
            return _shorten(cast(TextBlockParam, block)["text"])
    return ""
