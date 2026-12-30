"""Agent loop generator for the chat streaming pipeline.

Owns ``stream_generator``, the per-iteration event handler, and the message-
content helpers that the agent loop uses to inspect/repair conversation history.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from anthropic.types import (
    ContentBlockParam,
    MessageParam,
    RedactedThinkingBlockParam,
    TextBlockParam,
    TextCitationParam,
    ThinkingBlockParam,
    ToolParam,
    ToolResultBlockParam,
    ToolUseBlockParam,
)
from anthropic.types.message_stream_event import MessageStreamEvent

from approvals.reviewer import (
    ApprovalDecision,
    ApprovalReviewer,
    can_skip_approval,
)
from config import AGENT_MAX_ITERATIONS
from db.compactions import CompactionsRepository
from db.models import ChatMessage, UserConfiguration
from db.tool_approvals import ToolApproval, ToolApprovalStatus, ToolApprovalType
from extensions import enforce_usage_gates
from prompts import with_message_context
from provider_health import record_call_failure
from providers import LLMProvider, ProviderError
from services.citations import (
    CITATION_INSTRUCTION,
    CitableRef,
    CitationProcessor,
    CitationStreamProcessor,
)
from services.chat_memories import ChatMemory, notify_chat_finished
from services.compaction import DEFAULT_OUTPUT_RESERVE_TOKENS, ConversationCompactor
from services.usage import UsageContext, UsagePurpose, UsageTracker
from streaming.persist import (
    EndOfStreamReason,
    IterationLimitError,
    OAuthRequiredEvent,
    OutputLimitError,
    approval_required_event,
    automatic_approval_event,
    end_of_stream,
    oauth_event,
    parse_tool_call_inputs,
    partial_assistant_message,
    save_error_sse,
    sse_event,
    stream_error_sse,
)
from streaming.run import (
    _CANCEL_CHECK_INTERVAL_SECONDS,
    SteeringQueueEntry,
    close_run_if_steering_empty,
    is_run_cancelled,
    steering_queue_key,
)
from subagents.models import DELEGATE_TOOL_NAME, SUBAGENT_TOOL_NAMES, WAIT_TOOL_NAME
from subagents.results import (
    delegate_result_content,
    end_interrupted_call,
    interrupted_call_result,
)
from tools import (
    ConnectorToolHandler,
    ToolContext,
    ToolHandler,
    ToolProgressEvent,
    ToolRegistry,
    ToolResult,
)
from tools.ask_user_handler import TOOL_NAME as ASK_USER_TOOL_NAME
from tools.ask_user_handler import validate_question_input
from tools.turn_builder import build_turn_tools

if TYPE_CHECKING:
    from subagents.supervisor import SubagentSupervisor

logger = logging.getLogger(__name__)


async def _close_active_stream(
    stream: AsyncGenerator[MessageStreamEvent | CompactionStart | CompactionEnd, None],
) -> None:
    try:
        await stream.aclose()
    except Exception:
        logger.warning("Failed to close active chat stream", exc_info=True)


def _drain_progress(subagents: SubagentSupervisor | None) -> list[str]:
    if subagents is None:
        return []
    frames: list[str] = []
    while not subagents.progress.empty():
        event = subagents.progress.get_nowait()
        frames.append(sse_event(event.event_type, event.data))
    return frames


def _unavailable_while_subagents_run(
    tool_call: ToolUseBlockParam,
) -> ToolResultBlockParam:
    return ToolResultBlockParam(
        type="tool_result",
        tool_use_id=tool_call["id"],
        content=[
            {
                "type": "text",
                "text": (
                    f"{tool_call['name']} can't run while sub-agents are running. "
                    f"Only {', '.join(sorted(SUBAGENT_TOOL_NAMES))} are available "
                    "until every sub-agent has finished."
                ),
            }
        ],
        is_error=True,
    )


_EMPTY_RESPONSE_RECOVERY_PROMPT = (
    "Continue the original request. If the last result discovered or loaded a tool, "
    "call the appropriate available tool now. Do not stop without either making the "
    "next tool call or giving the user a clear explanation."
)


# ---------------------------------------------------------------------------
# Per-iteration event stream provider (with compaction retry)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CompactionStart:
    """Internal marker emitted before a compaction pass starts."""


@dataclass(frozen=True)
class CompactionEnd:
    """Internal marker emitted after a compaction pass finishes."""


async def event_stream_with_context_retry(
    turn_tools: list[dict],
    conversation_messages: list[MessageParam],
    llm_provider: LLMProvider,
    chat_user_id: str,
    chat_id: str,
    system_prompt: str,
    compactor: ConversationCompactor,
    latest_compaction_summary: str | None,
    summarizer_context_window_tokens: int,
    model_record_id: str | None = None,
    model_name: str | None = None,
    model_context_window_tokens: int | None = None,
    usage_purpose: UsagePurpose = UsagePurpose.CHAT,
    agent_run_id: str | None = None,
    memory_block: str | None = None,
) -> AsyncGenerator[MessageStreamEvent | CompactionStart | CompactionEnd, None]:
    """Stream events from the LLM provider with one automatic compaction retry
    on context-overflow errors.

    ``conversation_messages`` is mutated in-place when a compaction retry
    replaces the full history with a compacted version.
    """
    for llm_attempt in range(2):
        usage_ctx = UsageContext(
            user_id=chat_user_id,
            model_id=model_record_id or llm_provider.model_record_id,
            model_name=model_name or llm_provider.model_name,
            provider_type=llm_provider.provider_type,
            purpose=usage_purpose,
            chat_id=chat_id,
            agent_run_id=agent_run_id,
        )
        await enforce_usage_gates(usage_ctx)
        tracker = UsageTracker(usage_ctx)
        provider_messages = with_message_context(conversation_messages, memory_block)
        provider_system_prompt = system_prompt
        citable_index: dict[int, CitableRef] = {}
        if not llm_provider.supports_citations:
            citable_index = CitationProcessor.build_citable_index(provider_messages)
            if citable_index:
                provider_messages = CitationProcessor.prepare_messages(
                    provider_messages, citable_index
                )
                provider_system_prompt = (system_prompt or "") + CITATION_INSTRUCTION

        max_tokens = (
            compactor.output_tokens_for_request(
                provider_messages,
                turn_tools,
                provider_system_prompt,
                model_context_window_tokens,
            )
            if llm_provider.requires_max_tokens
            else None
        )
        raw_stream = llm_provider.stream_response(
            prompt="",
            messages=provider_messages,
            tools=turn_tools,
            max_tokens=max_tokens,
            system_prompt=provider_system_prompt,
            model=model_name or llm_provider.model_name,
        )
        tracked_stream = tracker.wrap_stream(raw_stream)
        processed_stream = tracked_stream
        if citable_index:
            processed_stream = CitationStreamProcessor(citable_index).process(
                tracked_stream
            )

        emitted_event = False
        try:
            async for wrapped_event in processed_stream:
                emitted_event = True
                yield wrapped_event
        except ProviderError as e:
            if e.is_context_overflow and llm_attempt == 0 and not emitted_event:
                logger.warning(
                    "Chat %s hit provider context limit; retrying once after forced compaction",
                    chat_id,
                )
                should_emit_progress = (
                    compactor.select_legacy_compaction_split(conversation_messages)
                    is not None
                )
                if should_emit_progress:
                    yield CompactionStart()
                conversation_messages[:] = await compactor.compact_conversation(
                    chat_id,
                    conversation_messages,
                    previous_summary=latest_compaction_summary,
                    summarizer_context_window_tokens=summarizer_context_window_tokens,
                )
                if should_emit_progress:
                    yield CompactionEnd()
                continue
            if usage_ctx.model_id is not None:
                await record_call_failure(usage_ctx.model_id, e)
            raise
        finally:
            try:
                await processed_stream.aclose()
            except Exception:
                logger.warning(
                    "Failed to close processed provider stream", exc_info=True
                )
            tracker.save()
        return


# ---------------------------------------------------------------------------
# Message-content helpers
# ---------------------------------------------------------------------------


def message_content_blocks(message: MessageParam) -> list[ContentBlockParam]:
    content = message["content"]
    if isinstance(content, str):
        return []
    return list(cast(Iterable[ContentBlockParam], content))


def tool_use_blocks(message: MessageParam) -> list[ToolUseBlockParam]:
    if message.get("role") != "assistant":
        return []
    return [
        cast(ToolUseBlockParam, block)
        for block in message_content_blocks(message)
        if block["type"] == "tool_use"
    ]


def tool_result_ids(message: MessageParam) -> set[str]:
    if message.get("role") != "user":
        return set()
    return {
        cast(ToolResultBlockParam, block)["tool_use_id"]
        for block in message_content_blocks(message)
        if block["type"] == "tool_result"
    }


def unanswered_tool_calls(messages: list[MessageParam]) -> list[ToolUseBlockParam]:
    answered_ids = {
        tool_result_id
        for message in messages
        for tool_result_id in tool_result_ids(message)
    }
    return [
        tool_use
        for message in messages
        for tool_use in tool_use_blocks(message)
        if tool_use["id"] not in answered_ids
    ]


def latest_intervention_tool_batch_ids(
    messages: list[MessageParam], intervention_tool_call_ids: set[str]
) -> set[str]:
    for message in reversed(messages):
        tool_calls = tool_use_blocks(message)
        tool_call_ids = {tool_call["id"] for tool_call in tool_calls}
        if tool_call_ids & intervention_tool_call_ids:
            return tool_call_ids
    return set()


def _is_tool_result_message(message: MessageParam) -> bool:
    blocks = message_content_blocks(message)
    return (
        message.get("role") == "user"
        and bool(blocks)
        and all(block["type"] == "tool_result" for block in blocks)
    )


def _tool_result_run_end(messages: list[MessageParam], start: int) -> int:
    """Index just past the contiguous run of tool-result user messages at ``start``."""
    end = start
    while end < len(messages) and _is_tool_result_message(messages[end]):
        end += 1
    return end


def resumable_batch_ids_for_interventions(
    messages: list[MessageParam],
    intervention_tool_call_ids: set[str],
) -> set[str]:
    """Tool-call ids of the latest intervention batch, only when that batch is
    still the terminal active turn.

    A batch is terminal when nothing but its own contiguous tool-result messages
    follow it. If a newer user/assistant turn exists, the batch's calls must not
    be resumed: appending their results after the newer turn would emit a
    ``tool`` message that does not directly follow the issuing assistant message,
    and splicing them into the earlier position would diverge from the persisted
    history. Such stale calls are instead marked interrupted by
    ``repair_interrupted_tool_calls`` and the newer turn proceeds.
    """
    batch_ids = latest_intervention_tool_batch_ids(messages, intervention_tool_call_ids)
    if not batch_ids:
        return set()
    for index, message in enumerate(messages):
        if {call["id"] for call in tool_use_blocks(message)} & batch_ids:
            if _tool_result_run_end(messages, index + 1) == len(messages):
                return batch_ids
            return set()
    return set()


def coalesce_adjacent_tool_result_messages(
    messages: list[MessageParam],
) -> list[MessageParam]:
    coalesced: list[MessageParam] = []
    for message in messages:
        blocks = message_content_blocks(message)
        is_tool_result_message = (
            message.get("role") == "user"
            and bool(blocks)
            and all(block["type"] == "tool_result" for block in blocks)
        )
        if is_tool_result_message and coalesced:
            previous_blocks = message_content_blocks(coalesced[-1])
            previous_is_tool_result_message = (
                coalesced[-1].get("role") == "user"
                and bool(previous_blocks)
                and all(block["type"] == "tool_result" for block in previous_blocks)
            )
            if previous_is_tool_result_message:
                coalesced[-1] = {"role": "user", "content": [*previous_blocks, *blocks]}
                continue
        coalesced.append(message)
    return coalesced


_INTERRUPTED_TOOL_RESULT_MARKER = (
    "did not complete because the previous response was interrupted"
)


def _interrupted_tool_result(tool_use: ToolUseBlockParam) -> ToolResultBlockParam:
    return ToolResultBlockParam(
        type="tool_result",
        tool_use_id=tool_use["id"],
        content=[
            {
                "type": "text",
                "text": (
                    f"Tool call {tool_use['name']} {_INTERRUPTED_TOOL_RESULT_MARKER}. "
                    "Treat this tool call as failed and retry it if the result is still needed."
                ),
            }
        ],
        is_error=True,
    )


def _joined_result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "\n".join(parts)
    return ""


def strip_synthetic_interrupted_results(
    messages: list[MessageParam],
    tool_call_ids: set[str],
) -> list[MessageParam]:
    """Drop synthetic interrupted-result placeholders for the given tool call ids.

    Keeps exactly one result per ``tool_call_id`` in the conversation: when a
    resumed call's real result is about to be appended, any repair placeholder
    for the same id is removed rather than duplicated. Placeholders only exist
    in-memory (never persisted), so stripping them leaves the DB history intact.
    """
    if not tool_call_ids:
        return messages
    stripped: list[MessageParam] = []
    for message in messages:
        blocks = message_content_blocks(message)
        kept = [
            block
            for block in blocks
            if not (
                block["type"] == "tool_result"
                and block.get("tool_use_id") in tool_call_ids
                and block.get("is_error")
                and _INTERRUPTED_TOOL_RESULT_MARKER
                in _joined_result_text(block.get("content", ""))
            )
        ]
        if len(kept) == len(blocks):
            stripped.append(message)
        elif message.get("role") == "user":
            # A user message emptied by stripping is dropped entirely.
            if kept:
                stripped.append({"role": "user", "content": kept})
        else:
            stripped.append(message)
    return stripped


def _is_interrupted_placeholder(block: ContentBlockParam) -> bool:
    return (
        block["type"] == "tool_result"
        and bool(block.get("is_error"))
        and _INTERRUPTED_TOOL_RESULT_MARKER
        in _joined_result_text(block.get("content", ""))
    )


async def interrupted_subagent_results(
    messages: list[MessageParam],
    *,
    chat_id: str,
    skip_tool_call_ids: set[str],
    resolved_by: str,
) -> dict[str, ToolResultBlockParam]:
    """Results for sub-agent tool calls the chat moved past, built from their
    sub-agent runs so that finished sub-agents keep their reports. Covers calls
    with no result yet and calls the web app answered with the generic
    interrupted placeholder when the user sent a new message."""
    answered: dict[str, bool] = {}
    for message in messages:
        for block in message_content_blocks(message):
            if block["type"] == "tool_result":
                answered[block["tool_use_id"]] = not _is_interrupted_placeholder(block)
    results: dict[str, ToolResultBlockParam] = {}
    for message in messages:
        for tool_use in tool_use_blocks(message):
            tool_call_id = tool_use["id"]
            if (
                tool_use["name"] not in SUBAGENT_TOOL_NAMES
                or tool_call_id in skip_tool_call_ids
                or answered.get(tool_call_id, False)
            ):
                continue
            outcomes = await end_interrupted_call(
                chat_id, tool_call_id, resolved_by=resolved_by
            )
            if not outcomes:
                continue
            content, is_error = delegate_result_content(outcomes)
            results[tool_call_id] = ToolResultBlockParam(
                type="tool_result",
                tool_use_id=tool_call_id,
                content=content,
                is_error=is_error,
            )
    return results


def repair_interrupted_tool_calls(
    messages: list[MessageParam],
    preserve_tool_call_ids: set[str] | None = None,
    known_results: dict[str, ToolResultBlockParam] | None = None,
) -> tuple[list[MessageParam], int]:
    """Insert ToolResultBlockParam placeholders for tool calls whose
    responses were lost (interrupted stream). A call in ``known_results`` gets
    that result instead, replacing any interrupted placeholder it already has."""
    known = known_results or {}
    if known:
        messages = strip_synthetic_interrupted_results(messages, set(known))
    repaired: list[MessageParam] = []
    repair_count = 0
    preserved_ids = preserve_tool_call_ids or set()

    for idx, message in enumerate(messages):
        tool_uses = tool_use_blocks(message)
        if not tool_uses:
            repaired.append(message)
            continue

        # A parallel batch can deliver its results across several consecutive
        # user messages (e.g. one call delayed behind an approval), so collect
        # answered ids from the whole contiguous tool-result run rather than only
        # the immediately-next message; checking just the next message would
        # mis-mark an already-answered call as interrupted and inject a duplicate
        # tool result into the next provider request.
        run_end = _tool_result_run_end(messages, idx + 1)
        answered_ids = {
            result_id
            for result_message in messages[idx + 1 : run_end]
            for result_id in tool_result_ids(result_message)
        }
        missing = [
            tool_use
            for tool_use in tool_uses
            if tool_use["id"] not in answered_ids
            and tool_use["id"] not in preserved_ids
        ]

        repaired.append(message)
        if not missing:
            continue

        missing_results = [
            known.get(tool_use["id"]) or _interrupted_tool_result(tool_use)
            for tool_use in missing
        ]
        if answered_ids and run_end > idx + 1:
            # Partially answered batch: fold the failure placeholders into the
            # last result message so the batch stays contiguous.
            last_result_message = messages[run_end - 1]
            content = last_result_message["content"]
            if isinstance(content, list):
                last_result_message = cast(MessageParam, dict(last_result_message))
                last_result_message["content"] = [*content, *missing_results]
                messages[run_end - 1] = last_result_message
                repair_count += len(missing_results)
                continue

        repaired.append({"role": "user", "content": missing_results})
        repair_count += len(missing_results)

    return repaired, repair_count


def drop_empty_assistant_messages(
    messages: list[MessageParam],
) -> list[MessageParam]:
    """Remove assistant messages with no content and no tool_use blocks."""
    kept: list[MessageParam] = []
    for message in messages:
        if message.get("role") == "assistant":
            if isinstance(message["content"], str):
                if message["content"]:
                    kept.append(message)
                continue
            blocks = message_content_blocks(message)
            has_tool_use = any(b.get("type") == "tool_use" for b in blocks)
            has_content = bool(blocks) and any(
                b.get("type") == "text" and b.get("text") for b in blocks
            )
            if not has_tool_use and not has_content:
                continue
        kept.append(message)
    return kept


def copy_provider_extras(src: object, dst: dict, keys: tuple[str, ...]) -> None:
    """Copy provider-declared sidecar fields off a Pydantic content_block
    instance onto its persisted TypedDict block."""
    for key in keys:
        value = getattr(src, key, None)
        if value is not None:
            dst[key] = value  # type: ignore[typeddict-unknown-key]


async def active_path_tool_call_ids(messages_repo, chat_id: str) -> set[str]:
    active_path = await messages_repo.get_active_path(chat_id)
    messages = [cast(MessageParam, dict(message.message)) for message in active_path]
    return {tool_use["id"] for tool_use in unanswered_tool_calls(messages)}


def steering_message_event(entry: SteeringQueueEntry) -> str:
    return sse_event(
        "steering_message",
        {
            "queue_entry": entry.to_json(),
            "message": entry.message,
        },
    )


def synthetic_superseded_tool_result(
    tool_call: ToolUseBlockParam,
) -> ToolResultBlockParam:
    return ToolResultBlockParam(
        type="tool_result",
        tool_use_id=tool_call["id"],
        content=[
            {
                "type": "text",
                "text": (
                    "This tool call was superseded by a newer user instruction "
                    "before it was executed. Do not execute it retroactively."
                ),
            }
        ],
        is_error=True,
    )


def _is_delegated(approval: ToolApproval, agent_run_id: str | None) -> bool:
    """Whether a sub-agent started by one of this loop's tool calls asked for
    the approval, rather than this loop itself."""
    return approval.agent_run_id is not None and approval.agent_run_id != agent_run_id


async def _superseded_results(
    tool_calls: list[ToolUseBlockParam],
    blocked: list[ToolApproval],
    answered_ids: set[str],
    *,
    chat_id: str,
    agent_run_id: str | None,
    resolved_by: str,
) -> list[ToolResultBlockParam]:
    """Results for blocked tool calls the user moved past with a new message.
    A `delegate` call still returns its finished sub-agents' reports."""
    blocked_ids = {
        approval.chat_tool_call_id
        for approval in blocked
        if approval.chat_tool_call_id is not None
    }
    delegated_ids = {
        approval.chat_tool_call_id
        for approval in blocked
        if _is_delegated(approval, agent_run_id)
    }
    results: list[ToolResultBlockParam] = []
    for tool_call in tool_calls:
        if tool_call["id"] not in blocked_ids or tool_call["id"] in answered_ids:
            continue
        if tool_call["id"] in delegated_ids:
            results.append(
                await interrupted_call_result(
                    chat_id, tool_call["id"], resolved_by=resolved_by
                )
            )
        else:
            results.append(synthetic_superseded_tool_result(tool_call))
    return results


async def _queued_steering_messages(
    redis_client, chat_id: str
) -> list[SteeringQueueEntry]:
    if redis_client is None:
        return []
    raw_entries = await redis_client.lrange(steering_queue_key(chat_id), 0, -1)
    return [SteeringQueueEntry.from_json(raw) for raw in raw_entries]


async def _close_without_steering(redis_client, chat_id: str) -> bool:
    if redis_client is None:
        return True
    return await close_run_if_steering_empty(redis_client, chat_id)


async def _transform_steering_message(
    entry: SteeringQueueEntry, transform
) -> MessageParam:
    if transform is None:
        return cast(MessageParam, entry.message)
    return await transform(entry)


def _user_message_text(message: MessageParam) -> str | None:
    content = message.get("content")
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            block_text = block.get("text")
            if isinstance(block_text, str):
                parts.append(block_text)
        text = " ".join(parts).strip()
        return text or None
    return None


def oauth_event_from_approval(approval: ToolApproval) -> OAuthRequiredEvent:
    chat_tool_call_id = approval.chat_tool_call_id
    if (
        chat_tool_call_id is None
        or approval.source_id is None
        or approval.source_type is None
        or approval.provider is None
        or approval.oauth_start_url is None
    ):
        raise ValueError(f"OAuth approval {approval.id} is missing required metadata")
    return oauth_event(
        approval.id,
        chat_tool_call_id,
        approval.tool_name,
        approval.source_id,
        approval.source_type,
        approval.provider,
        approval.oauth_start_url,
        approval.agent_run_id,
        approval.subagent_title,
    )


async def execute_tool_with_progress(
    registry: ToolRegistry,
    tool_call: ToolUseBlockParam,
    context: ToolContext,
    progress: asyncio.Queue[ToolProgressEvent] | None = None,
) -> AsyncIterator[str | ToolResult]:
    """Run one tool call, yielding the SSE frames of any progress it reports
    while it runs, then its result.

    Long-running tools such as the sub-agent ``wait`` would otherwise leave
    the client with no events for minutes. ``progress`` is a queue that other
    work, such as background sub-agents, also reports to.
    """
    queue: asyncio.Queue[ToolProgressEvent] = progress or asyncio.Queue()
    call_context = dataclasses.replace(
        context, tool_call_id=tool_call["id"], emit_progress=queue.put_nowait
    )
    task = asyncio.create_task(
        registry.execute(
            tool_call["name"], cast(dict, tool_call["input"]), call_context
        )
    )
    try:
        while not task.done():
            getter = asyncio.create_task(queue.get())
            await asyncio.wait({task, getter}, return_when=asyncio.FIRST_COMPLETED)
            if not getter.done():
                getter.cancel()
                await asyncio.gather(getter, return_exceptions=True)
            if getter.done() and not getter.cancelled():
                event = getter.result()
                yield sse_event(event.event_type, event.data)
        while not queue.empty():
            event = queue.get_nowait()
            yield sse_event(event.event_type, event.data)
        yield task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


# ---------------------------------------------------------------------------
# Prepared chat stream helper
# ---------------------------------------------------------------------------


async def prepare_and_stream_chat(
    *,
    chat_id: str,
    redis_client,
    chat_messages: list[ChatMessage],
    messages: list[MessageParam],
    compactor: ConversationCompactor,
    compactions_repo: CompactionsRepository,
    target_provider: LLMProvider,
    initial_tools: list[ToolParam],
    llm_provider: LLMProvider,
    model_record_id: str | None = None,
    model_name: str | None = None,
    chat_user_id: str,
    tool_user_id: str | None = None,
    user_email: str | None = None,
    user_groups: list[str] | None = None,
    user_configuration: UserConfiguration | None = None,
    tool_skip_perm: bool = False,
    system_prompt: str,
    registry: ToolRegistry,
    always_on_handlers: list[ToolHandler],
    connector_handler: ConnectorToolHandler | None,
    loaded_toolsets: set[str],
    memory: ChatMemory | None = None,
    project_id: str | None = None,
    approvals_repo=None,
    pending_interventions: list[ToolApproval] | None = None,
    output_reserve_tokens: int = DEFAULT_OUTPUT_RESERVE_TOKENS,
    transform_steering_message=None,
    subagents: SubagentSupervisor | None = None,
    agent_id: str | None = None,
    approval_reviewer: ApprovalReviewer | None = None,
) -> AsyncGenerator[str, None]:
    compaction_started = asyncio.Event()
    continue_compaction = asyncio.Event()
    prepare_task: asyncio.Task | None = None
    start_wait_task: asyncio.Task | None = None
    emitted_compaction_start = False

    async def on_compaction_start() -> None:
        compaction_started.set()
        await continue_compaction.wait()

    try:
        prepare_task = asyncio.create_task(
            compactor.prepare_chat_conversation(
                chat_id=chat_id,
                chat_messages=chat_messages,
                messages=messages,
                compactions_repo=compactions_repo,
                target_provider=target_provider,
                tools=initial_tools,
                system_prompt=system_prompt,
                max_output_tokens=output_reserve_tokens,
                on_compaction_start=on_compaction_start,
            )
        )
        start_wait_task = asyncio.create_task(compaction_started.wait())
        completed, _ = await asyncio.wait(
            {prepare_task, start_wait_task},
            return_when=asyncio.FIRST_COMPLETED,
        )

        if start_wait_task in completed:
            emitted_compaction_start = True
            try:
                yield sse_event("compaction_start", {})
            finally:
                continue_compaction.set()
        else:
            start_wait_task.cancel()
            await asyncio.gather(start_wait_task, return_exceptions=True)
            start_wait_task = None

        prepared = await prepare_task
        prepare_task = None
        if emitted_compaction_start:
            yield sse_event("compaction_end", {})
        prepared_messages = prepared.messages
        latest_compaction = prepared.latest_compaction
        summarizer_context = prepared.summarizer_context
        logger.info(
            "Resolved context windows for chat %s: model=%s (%s), summarizer=%s (%s)",
            chat_id,
            prepared.model_context.tokens,
            prepared.model_context.source,
            summarizer_context.tokens,
            summarizer_context.source,
        )

        original_user_query = None
        for msg in prepared_messages:
            if msg.get("role") == "user":
                content = msg.get("content", "")
                if isinstance(content, str):
                    original_user_query = content
                    break
                if isinstance(content, list):
                    text_parts = [
                        block.get("text", "")
                        for block in content
                        if isinstance(block, dict) and block.get("type") == "text"
                    ]
                    if text_parts:
                        original_user_query = " ".join(text_parts)
                        break

        # Closing the loop's generator right away, rather than when Python
        # finalizes it, is what stops its sub-agents on Stop.
        async with contextlib.aclosing(
            stream_generator(
                chat_id,
                redis_client,
                prepared_messages,
                llm_provider,
                chat_user_id,
                tool_user_id=tool_user_id,
                user_email=user_email,
                user_groups=user_groups,
                user_configuration=user_configuration,
                tool_skip_perm=tool_skip_perm,
                system_prompt=system_prompt,
                registry=registry,
                always_on_handlers=always_on_handlers,
                connector_handler=connector_handler,
                loaded_toolsets=loaded_toolsets,
                compactor=compactor,
                latest_compaction_summary=(
                    latest_compaction.summary if latest_compaction else None
                ),
                summarizer_context_window_tokens=summarizer_context.tokens,
                model_context_window_tokens=prepared.model_context.tokens,
                memory=memory,
                project_id=project_id,
                approvals_repo=approvals_repo,
                pending_interventions=pending_interventions,
                original_user_query=original_user_query,
                model_record_id=model_record_id,
                model_name=model_name,
                transform_steering_message=transform_steering_message,
                subagents=subagents,
                agent_id=agent_id,
                approval_reviewer=approval_reviewer,
            )
        ) as events:
            async for event in events:
                yield event
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.error(
            "Failed to prepare conversation for chat %s: %s",
            chat_id,
            exc,
            exc_info=True,
        )
        yield save_error_sse(exc)
        yield stream_error_sse(exc)
    finally:
        continue_compaction.set()
        pending_tasks = [
            task
            for task in (prepare_task, start_wait_task)
            if task is not None and not task.done()
        ]
        for task in pending_tasks:
            task.cancel()
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)


# ---------------------------------------------------------------------------
# The main generator
# ---------------------------------------------------------------------------


async def stream_generator(
    chat_id: str,
    redis_client,
    messages: list[MessageParam],
    llm_provider: LLMProvider,
    chat_user_id: str,
    *,
    tool_user_id: str | None = None,
    user_email: str | None = None,
    user_groups: list[str] | None = None,
    user_configuration=None,
    tool_skip_perm: bool = False,
    system_prompt: str,
    registry: ToolRegistry,
    always_on_handlers: list[ToolHandler],
    connector_handler: ConnectorToolHandler | None,
    loaded_toolsets: set[str],
    compactor: ConversationCompactor,
    latest_compaction_summary: str | None = None,
    summarizer_context_window_tokens: int = 0,
    model_context_window_tokens: int | None = None,
    memory: ChatMemory | None = None,
    project_id: str | None = None,
    approvals_repo=None,
    pending_interventions: list[ToolApproval] | None = None,
    original_user_query: str | None = None,
    model_record_id: str | None = None,
    model_name: str | None = None,
    transform_steering_message=None,
    max_iterations: int | None = None,
    accept_steering: bool = True,
    usage_purpose: UsagePurpose = UsagePurpose.CHAT,
    agent_run_id: str | None = None,
    agent_id: str | None = None,
    subagents: SubagentSupervisor | None = None,
    inbox: Callable[[], list[MessageParam]] | None = None,
    approval_reviewer: ApprovalReviewer | None = None,
) -> AsyncGenerator[str, None]:
    """Core agent loop: yields SSE event strings.

    Chats and their sub-agents both run on this loop. A sub-agent shares its
    chat's cancel flag but never takes the chat's steering messages or closes
    the chat's run, so it passes ``accept_steering=False``.

    ``subagents`` runs the chat's sub-agents in the background. While any is
    live, the model only gets the sub-agent tools, and it can't end its turn
    until it has waited for all of them.

    ``inbox`` gives a sub-agent the main agent's messages, which the loop adds
    to the conversation before each model call.

    ``approval_reviewer`` may let a call that needs approval run without asking.
    Without one, every such call asks.
    """
    steering_redis = redis_client if accept_steering else None
    # Paused sub-agents stay paused only when the run ends to wait for the
    # user; then the user's answer continues them.
    paused_for_user = False
    active_stream: (
        AsyncGenerator[MessageStreamEvent | CompactionStart | CompactionEnd, None]
        | None
    ) = None
    try:
        conversation_messages = messages.copy()
        content_blocks: list[TextBlockParam | ToolUseBlockParam] = []
        content_blocks_finalized = False

        own_interventions = [
            approval
            for approval in pending_interventions or []
            if not _is_delegated(approval, agent_run_id)
        ]
        approval_interventions_by_tool_call_id = {
            approval.tool_call_id: approval
            for approval in own_interventions
            if approval.tool_call_id is not None
            and approval.approval_type == ToolApprovalType.APPROVAL
        }
        oauth_interventions_by_tool_call_id = {
            approval.tool_call_id: approval
            for approval in own_interventions
            if approval.tool_call_id is not None
            and approval.approval_type == ToolApprovalType.OAUTH
        }
        unanswered_calls = unanswered_tool_calls(conversation_messages)
        unanswered_ids = {tool_call["id"] for tool_call in unanswered_calls}

        # Approvals that sub-agents asked for, by the `delegate` call that
        # started them. That call waits until the user has answered at least
        # one of them; running it again then continues the sub-agents.
        delegated_by_tool_call_id: dict[str, list[ToolApproval]] = {}
        for approval in pending_interventions or []:
            if (
                _is_delegated(approval, agent_run_id)
                and approval.chat_tool_call_id in unanswered_ids
            ):
                delegated_by_tool_call_id.setdefault(
                    cast(str, approval.chat_tool_call_id), []
                ).append(approval)
        blocked_delegated = [
            approval
            for approvals in delegated_by_tool_call_id.values()
            if all(
                approval.status == ToolApprovalStatus.PENDING for approval in approvals
            )
            for approval in approvals
        ]

        approved_oauth_keys = {
            (approval.source_id, approval.source_type, approval.provider)
            for tool_call_id, approval in oauth_interventions_by_tool_call_id.items()
            if tool_call_id in unanswered_ids
            and approval.status == ToolApprovalStatus.APPROVED
        }
        blocked_oauth = next(
            (
                approval
                for tool_call_id, approval in oauth_interventions_by_tool_call_id.items()
                if tool_call_id in unanswered_ids
                and approval.status == ToolApprovalStatus.PENDING
                and (approval.source_id, approval.source_type, approval.provider)
                not in approved_oauth_keys
            ),
            None,
        )
        if blocked_oauth is None:
            blocked_oauth = next(
                (
                    approval
                    for approval in blocked_delegated
                    if approval.approval_type == ToolApprovalType.OAUTH
                ),
                None,
            )
        blocked_intervention_queue = await _queued_steering_messages(
            steering_redis, chat_id
        )
        blocked_intervention_queued = (
            blocked_intervention_queue[0] if blocked_intervention_queue else None
        )
        if blocked_oauth is not None and blocked_intervention_queued is None:
            if await _close_without_steering(steering_redis, chat_id):
                yield sse_event(
                    "oauth_required", oauth_event_from_approval(blocked_oauth)
                )
                yield end_of_stream(
                    EndOfStreamReason.OAUTH_REQUIRED, message="OAuth required"
                )
                return
            blocked_intervention_queue = await _queued_steering_messages(
                steering_redis, chat_id
            )
            blocked_intervention_queued = (
                blocked_intervention_queue[0] if blocked_intervention_queue else None
            )

        blocked_approvals = [
            approval
            for tool_call_id, approval in approval_interventions_by_tool_call_id.items()
            if tool_call_id in unanswered_ids
            and approval.status == ToolApprovalStatus.PENDING
        ] + [
            approval
            for approval in blocked_delegated
            if approval.approval_type == ToolApprovalType.APPROVAL
        ]
        if blocked_approvals and blocked_intervention_queued is None:
            if await _close_without_steering(steering_redis, chat_id):
                yield sse_event(
                    "approval_required",
                    approval_required_event(blocked_approvals, tool_use_blocks),
                )
                yield end_of_stream(
                    EndOfStreamReason.APPROVAL_REQUIRED, message="Approval required"
                )
                return
            blocked_intervention_queue = await _queued_steering_messages(
                steering_redis, chat_id
            )
            blocked_intervention_queued = (
                blocked_intervention_queue[0] if blocked_intervention_queue else None
            )

        if blocked_intervention_queued is not None and (
            blocked_oauth or blocked_approvals
        ):
            if approvals_repo is None:
                raise ValueError("Tool approvals repository is required")
            blocked = [
                approval
                for approval in [*blocked_approvals, blocked_oauth, *blocked_delegated]
                if approval is not None
            ]
            blocked_ids = {
                approval.chat_tool_call_id
                for approval in blocked
                if approval.chat_tool_call_id is not None
            }
            superseded_results = await _superseded_results(
                unanswered_calls,
                blocked,
                set(),
                chat_id=chat_id,
                agent_run_id=agent_run_id,
                resolved_by=chat_user_id,
            )
            conversation_messages = strip_synthetic_interrupted_results(
                conversation_messages, blocked_ids
            )
            conversation_messages.append(
                {"role": "user", "content": superseded_results}
            )
            for result in superseded_results:
                yield sse_event("message", result)
            yield sse_event(
                "save_message",
                {"role": "user", "content": superseded_results},
            )
            for approval in (
                [*blocked_approvals, blocked_oauth]
                if blocked_oauth
                else blocked_approvals
            ):
                if approval is not None:
                    await approvals_repo.update_status(
                        approval.id, ToolApprovalStatus.EXPIRED, chat_user_id
                    )
            for queued in blocked_intervention_queue:
                yield steering_message_event(queued)
                conversation_messages.append(
                    await _transform_steering_message(
                        queued, transform_steering_message
                    )
                )
            blocked_intervention_queued = None
            unanswered_calls = unanswered_tool_calls(conversation_messages)
            unanswered_ids = {tool_call["id"] for tool_call in unanswered_calls}

        intervention_tool_call_ids = (
            set(approval_interventions_by_tool_call_id)
            | set(oauth_interventions_by_tool_call_id)
            | set(delegated_by_tool_call_id)
        )
        resumable_batch_ids = resumable_batch_ids_for_interventions(
            conversation_messages, intervention_tool_call_ids
        )
        resumable_tool_calls = [
            tool_call
            for tool_call in unanswered_calls
            if tool_call["id"] in resumable_batch_ids
        ]

        logger.info(
            f"Starting conversation with {len(conversation_messages)} initial messages"
        )

        # Extract the first user message for caching purposes
        original_user_query_final = original_user_query
        if original_user_query_final is None:
            for msg in conversation_messages:
                if msg.get("role") == "user":
                    raw = msg.get("content", "")
                    if isinstance(raw, str):
                        original_user_query_final = raw
                        break
                    elif isinstance(raw, list):
                        parts = [
                            b.get("text", "")
                            for b in raw
                            if isinstance(b, dict) and b.get("type") == "text"
                        ]
                        if parts:
                            original_user_query_final = " ".join(parts)
                            break

        context = ToolContext(
            chat_id=chat_id,
            user_id=tool_user_id,
            user_email=user_email,
            user_groups=user_groups,
            user_configuration=user_configuration,
            project_id=project_id,
            original_user_query=original_user_query_final,
            skip_permission_check=tool_skip_perm,
            agent_id=agent_id,
            agent_run_id=agent_run_id,
            acting_user_id=chat_user_id,
        )
        if blocked_intervention_queue:
            latest_steering = _user_message_text(
                await _transform_steering_message(
                    blocked_intervention_queue[-1], transform_steering_message
                )
            )
            if latest_steering is not None:
                context.original_user_query = latest_steering

        if approvals_repo is None:
            raise ValueError("Tool approvals repository is required")

        assistant_message: MessageParam | None = None
        turn_iterations = 0
        steering_turns = 0
        max_steering_turns = 8

        async def inject_steering(entries: list[SteeringQueueEntry]):
            nonlocal steering_turns, turn_iterations
            if not entries or steering_turns >= max_steering_turns:
                return
            for entry in entries:
                yield steering_message_event(entry)
                transformed = await _transform_steering_message(
                    entry, transform_steering_message
                )
                conversation_messages.append(transformed)
                query = _user_message_text(transformed)
                if query is not None:
                    context.original_user_query = query
            steering_turns += 1
            turn_iterations = 0

        # A message accepted immediately before an earlier run stopped is
        # injected before the first new provider request. It was still queued
        # at the same safe boundary as any other follow-up.
        async for steering_event in inject_steering(
            await _queued_steering_messages(steering_redis, chat_id)
        ):
            yield steering_event

        # ----- Main agent loop -------------------------------------------------
        iteration_limit = (
            AGENT_MAX_ITERATIONS if max_iterations is None else max_iterations
        )
        model_iteration = 0
        hit_iteration_limit = False
        empty_response_retries = 0
        while turn_iterations < iteration_limit:
            if await is_run_cancelled(redis_client, chat_id):
                logger.info(f"Run cancelled, stopping stream for chat {chat_id}")
                break

            content_blocks = []
            content_blocks_finalized = False
            parse_errors_by_tool_call_id: dict[str, ToolResultBlockParam] = {}
            if resumable_tool_calls:
                tool_calls = resumable_tool_calls
                resumable_tool_calls = []
                logger.info("Processing %s resumed tool calls", len(tool_calls))
            else:
                turn_iterations += 1
                model_iteration += 1
                logger.info("Model iteration %s/%s", model_iteration, iteration_limit)
                for message in inbox() if inbox is not None else []:
                    conversation_messages.append(message)
                    yield sse_event("save_message", message)
                conversation_messages = coalesce_adjacent_tool_result_messages(
                    conversation_messages
                )
                provider_extras = llm_provider.PERSISTED_BLOCK_EXTRAS

                turn_tools = build_turn_tools(
                    always_on_handlers,
                    connector_handler,
                    loaded_toolsets,
                )
                if subagents is not None and subagents.is_live():
                    turn_tools = [
                        tool
                        for tool in turn_tools
                        if tool["name"] in SUBAGENT_TOOL_NAMES
                    ]

                logger.info("Sending request to LLM provider")

                stream = event_stream_with_context_retry(
                    turn_tools,
                    conversation_messages,
                    llm_provider,
                    chat_user_id,
                    chat_id,
                    system_prompt,
                    compactor,
                    latest_compaction_summary,
                    summarizer_context_window_tokens,
                    model_record_id=model_record_id,
                    model_name=model_name,
                    model_context_window_tokens=model_context_window_tokens,
                    usage_purpose=usage_purpose,
                    agent_run_id=agent_run_id,
                    memory_block=memory.block if memory else None,
                )
                active_stream = stream

                event_index = 0
                message_stop_received = False
                output_limit_reached = False
                pending_message_sses: list[str] = []
                message_stream_started = False
                cancelled = False
                last_cancel_check_at = 0.0
                async for event in stream:
                    for frame in _drain_progress(subagents):
                        yield frame
                    if isinstance(event, CompactionStart):
                        yield sse_event("compaction_start", {})
                        continue
                    if isinstance(event, CompactionEnd):
                        yield sse_event("compaction_end", {})
                        continue

                    logger.debug(f"Received event: {event} (index: {event_index})")
                    event_index += 1

                    now = asyncio.get_running_loop().time()
                    if now - last_cancel_check_at >= _CANCEL_CHECK_INTERVAL_SECONDS:
                        last_cancel_check_at = now
                        if await is_run_cancelled(redis_client, chat_id):
                            cancelled = True
                            break

                    if event.type == "message_start":
                        logger.info("Message start received.")

                    if event.type == "content_block_delta":
                        logger.debug(
                            f"Content block delta received at index {event.index}: {event.delta}"
                        )
                        if event.delta.type == "text_delta":
                            if event.index >= len(content_blocks):
                                logger.warning(
                                    f"Received text delta for unknown content block index {event.index}, creating new text block"
                                )
                                content_blocks.append(
                                    TextBlockParam(type="text", text="")
                                )
                            text_block = cast(
                                TextBlockParam, content_blocks[event.index]
                            )
                            text_block["text"] += event.delta.text
                        elif event.delta.type == "input_json_delta":
                            if event.index >= len(content_blocks):
                                logger.warning(
                                    f"Received input JSON delta for unknown content block index {event.index}, creating new tool use block"
                                )
                                content_blocks.append(
                                    ToolUseBlockParam(
                                        type="tool_use", id="", name="", input=""
                                    )
                                )
                            tool_use_block = cast(
                                ToolUseBlockParam, content_blocks[event.index]
                            )
                            tool_use_block["input"] = (
                                cast(str, tool_use_block["input"])
                                + event.delta.partial_json
                            )
                        elif event.delta.type == "thinking_delta":
                            if event.index >= len(content_blocks):
                                logger.warning(
                                    f"Received thinking delta for unknown content block index {event.index}, creating new thinking block"
                                )
                                content_blocks.append(
                                    ThinkingBlockParam(
                                        type="thinking", thinking="", signature=""
                                    )
                                )
                            thinking_block = cast(
                                ThinkingBlockParam, content_blocks[event.index]
                            )
                            thinking_block["thinking"] = (
                                cast(str, thinking_block.get("thinking", ""))
                                + event.delta.thinking
                            )
                        elif event.delta.type == "signature_delta":
                            # Anthropic streams the thinking signature separately
                            # from the block; it is required for multi-turn
                            # continuity, so carry it onto the thinking block.
                            if event.index >= len(content_blocks):
                                logger.warning(
                                    f"Received signature delta for unknown content block index {event.index}, creating new thinking block"
                                )
                                content_blocks.append(
                                    ThinkingBlockParam(
                                        type="thinking", thinking="", signature=""
                                    )
                                )
                            signature_block = cast(
                                ThinkingBlockParam, content_blocks[event.index]
                            )
                            signature_block["signature"] = event.delta.signature
                        elif event.delta.type == "citations_delta":
                            if event.index >= len(content_blocks):
                                logger.warning(
                                    f"Received citations delta for unknown content block index {event.index}, creating new citations block"
                                )
                                content_blocks.append(
                                    TextBlockParam(type="text", text="", citations=[])
                                )
                            text_block = cast(
                                TextBlockParam, content_blocks[event.index]
                            )
                            if (
                                "citations" not in text_block
                                or not text_block["citations"]
                            ):
                                text_block["citations"] = []
                            citations = cast(
                                list[TextCitationParam], text_block["citations"]
                            )
                            citations.append(
                                CitationProcessor.convert_delta_to_param(event.delta)
                            )

                    elif event.type == "content_block_start":
                        if event.content_block.type == "text":
                            logger.info(f"Text block start: {event.content_block.text}")
                            text_block: TextBlockParam = TextBlockParam(
                                type="text", text=event.content_block.text
                            )
                            copy_provider_extras(
                                event.content_block, text_block, provider_extras
                            )
                            content_blocks.append(text_block)
                        elif event.content_block.type == "tool_use":
                            logger.info(
                                f"Tool use block start: {event.content_block.name} (id: {event.content_block.id})"
                            )
                            tool_block: ToolUseBlockParam = ToolUseBlockParam(
                                type="tool_use",
                                id=event.content_block.id,
                                name=event.content_block.name,
                                input="",
                            )
                            copy_provider_extras(
                                event.content_block, tool_block, provider_extras
                            )
                            content_blocks.append(tool_block)
                        elif event.content_block.type == "thinking":
                            logger.info("Thinking block start")
                            content_blocks.append(
                                ThinkingBlockParam(
                                    type="thinking",
                                    thinking=event.content_block.thinking,
                                    signature=event.content_block.signature,
                                )
                            )
                        elif event.content_block.type == "redacted_thinking":
                            logger.info("Redacted thinking block start")
                            content_blocks.append(
                                RedactedThinkingBlockParam(
                                    type="redacted_thinking",
                                    data=event.content_block.data,
                                )
                            )
                        else:
                            # Keep provider content block indexes aligned for any
                            # block type we don't model, so later deltas land on
                            # the correct slot instead of synthesizing a bogus
                            # tool_use block with an empty id.
                            logger.info(
                                f"Content block start for unhandled type: {event.content_block.type}"
                            )
                            content_blocks.append(
                                cast(
                                    ContentBlockParam,
                                    dict(event.content_block),
                                )
                            )

                    elif event.type == "citation":
                        logger.info(f"Citation received: {event.citation}")
                    elif event.type == "message_delta":
                        if event.delta.stop_reason == "max_tokens":
                            output_limit_reached = True
                    elif event.type == "message_stop":
                        logger.info("Message stop received.")
                        message_stop_received = True

                    event_json = event.to_json(indent=None)
                    event_sse = f"event: message\ndata: {event_json}\n\n"
                    has_substantive_content = any(
                        block["type"] == "tool_use"
                        or (
                            block["type"] == "text"
                            and str(block.get("text", "")).strip()
                        )
                        for block in content_blocks
                    )
                    if not message_stream_started:
                        # Buffer the entire provider envelope until it contains
                        # a tool call or non-whitespace text. Providers commonly
                        # emit an empty text block before stopping; exposing that
                        # envelope would create a duplicate assistant stream when
                        # the empty-response retry below runs.
                        pending_message_sses.append(event_sse)
                        if has_substantive_content:
                            for pending_sse in pending_message_sses:
                                yield pending_sse
                            pending_message_sses.clear()
                            message_stream_started = True
                    else:
                        logger.debug("Yielding event to client: %s", event_json)
                        yield event_sse

                    if message_stop_received or output_limit_reached:
                        break

                await stream.aclose()
                active_stream = None

                # ----- Per-iteration post-processing --------------------------------
                if cancelled:
                    assistant_message = partial_assistant_message(content_blocks)
                    if assistant_message is not None:
                        conversation_messages.append(assistant_message)
                        yield f"event: save_message\ndata: {json.dumps(assistant_message)}\n\n"
                    break

                if output_limit_reached:
                    partial = partial_assistant_message(
                        [
                            block
                            for block in content_blocks
                            if (
                                block["type"] == "text"
                                and str(block.get("text", "")).strip()
                            )
                            or (
                                block["type"] == "thinking"
                                and bool(block.get("signature"))
                            )
                        ]
                    )
                    error = OutputLimitError()
                    persisted_partial = partial or {"role": "assistant", "content": []}
                    if partial is not None:
                        conversation_messages.append(partial)
                    yield save_error_sse(error, partial_message=persisted_partial)
                    yield stream_error_sse(error)
                    return

                tool_calls = [b for b in content_blocks if b["type"] == "tool_use"]
                has_text = any(
                    b["type"] == "text" and str(b.get("text", "")).strip()
                    for b in content_blocks
                )
                if not tool_calls and not has_text:
                    if empty_response_retries < 1:
                        empty_response_retries += 1
                        logger.warning(
                            "Provider returned an empty response in iteration %s; "
                            "retrying once with a continuation prompt",
                            model_iteration,
                        )
                        conversation_messages.append(
                            {"role": "user", "content": _EMPTY_RESPONSE_RECOVERY_PROMPT}
                        )
                        continue

                    # Preserve the provider's final empty response after the
                    # single recovery attempt has already been exhausted.
                    for pending_sse in pending_message_sses:
                        yield pending_sse
                    pending_message_sses.clear()
                if (
                    not tool_calls
                    and subagents is not None
                    and subagents.needs_wait()
                    and not await _queued_steering_messages(steering_redis, chat_id)
                ):
                    # The model can't end its turn while sub-agents run, so the
                    # loop waits for them on its behalf. A real tool call keeps
                    # the stored conversation alternating between roles.
                    auto_wait = ToolUseBlockParam(
                        type="tool_use",
                        id=f"toolu_{uuid.uuid4().hex}",
                        name=WAIT_TOOL_NAME,
                        input="",
                    )
                    content_blocks.append(auto_wait)
                    tool_calls = [auto_wait]
                parse_errors = parse_tool_call_inputs(
                    cast(list[ToolUseBlockParam], tool_calls)
                )
                parse_errors_by_tool_call_id = {
                    error["tool_use_id"]: error for error in parse_errors
                }

                assistant_message = {"role": "assistant", "content": content_blocks}
                conversation_messages.append(assistant_message)
                yield f"event: save_message\ndata: {json.dumps(assistant_message)}\n\n"
                content_blocks_finalized = True

                if not tool_calls:
                    # A message that arrived during the last model call gets
                    # one more turn instead of being left unread.
                    unread = inbox() if inbox is not None else []
                    if unread:
                        for message in unread:
                            conversation_messages.append(message)
                            yield sse_event("save_message", message)
                        continue
                    logger.info(
                        f"No tool calls in iteration {model_iteration}, checking for steering"
                    )
                    queued = await _queued_steering_messages(steering_redis, chat_id)
                    if queued:
                        async for steering_event in inject_steering(queued):
                            yield steering_event
                        continue
                    if await _close_without_steering(steering_redis, chat_id):
                        break
                    # An enqueue won the atomic final-check race. Re-enter the
                    # loop and inject it before another provider request.
                    continue

                logger.info(f"Processing {len(tool_calls)} tool calls")

            if await is_run_cancelled(redis_client, chat_id):
                logger.info(f"Run cancelled before tool execution for chat {chat_id}")
                break

            if subagents is not None and (
                subagents.is_live()
                or any(call["name"] == DELEGATE_TOOL_NAME for call in tool_calls)
            ):
                for tool_call in tool_calls:
                    if (
                        tool_call["name"] not in SUBAGENT_TOOL_NAMES
                        and tool_call["id"] not in parse_errors_by_tool_call_id
                    ):
                        parse_errors_by_tool_call_id[tool_call["id"]] = (
                            _unavailable_while_subagents_run(tool_call)
                        )

            for tool_call in tool_calls:
                if (
                    tool_call["name"] == ASK_USER_TOOL_NAME
                    and tool_call["id"] not in parse_errors_by_tool_call_id
                ):
                    problem = validate_question_input(tool_call["input"])
                    if problem is not None:
                        parse_errors_by_tool_call_id[tool_call["id"]] = (
                            ToolResultBlockParam(
                                type="tool_result",
                                tool_use_id=tool_call["id"],
                                content=[{"type": "text", "text": problem}],
                                is_error=True,
                            )
                        )

            # Preflight credentials before asking for user approval. This keeps
            # blocked write tools from showing an approval card before the user
            # has connected the OAuth credential needed to run them.
            oauth_required: list[ToolApproval] = []
            for tool_call in tool_calls:
                if tool_call["id"] in parse_errors_by_tool_call_id:
                    continue
                payload = await registry.check_oauth_required(
                    tool_call["name"], tool_call["input"], context
                )
                if payload is None:
                    continue
                oauth_intervention = oauth_interventions_by_tool_call_id.get(
                    tool_call["id"]
                )
                if oauth_intervention is None:
                    oauth_intervention = await approvals_repo.create_pending(
                        chat_id=chat_id,
                        user_id=chat_user_id,
                        tool_name=tool_call["name"],
                        tool_input=tool_call["input"],
                        tool_call_id=tool_call["id"],
                        approval_type=ToolApprovalType.OAUTH,
                        source_id=payload.source_id,
                        source_type=payload.source_type,
                        provider=payload.provider,
                        oauth_start_url=payload.oauth_start_url,
                        agent_run_id=agent_run_id,
                    )
                    oauth_interventions_by_tool_call_id[tool_call["id"]] = (
                        oauth_intervention
                    )
                elif oauth_intervention.status == ToolApprovalStatus.APPROVED:
                    await approvals_repo.update_status(
                        oauth_intervention.id,
                        ToolApprovalStatus.PENDING,
                        chat_user_id,
                    )
                oauth_required.append(oauth_intervention)

            oauth_required_ids = {approval.tool_call_id for approval in oauth_required}
            if oauth_required:
                queued_entries = await _queued_steering_messages(
                    steering_redis, chat_id
                )
                if not queued_entries:
                    if await _close_without_steering(steering_redis, chat_id):
                        for oauth_intervention in oauth_required:
                            yield sse_event(
                                "oauth_required",
                                oauth_event_from_approval(oauth_intervention),
                            )
                        yield end_of_stream(
                            EndOfStreamReason.OAUTH_REQUIRED, message="OAuth required"
                        )
                        return
                    queued_entries = await _queued_steering_messages(
                        steering_redis, chat_id
                    )
                if not queued_entries:
                    for oauth_intervention in oauth_required:
                        yield sse_event(
                            "oauth_required",
                            oauth_event_from_approval(oauth_intervention),
                        )
                    yield end_of_stream(
                        EndOfStreamReason.OAUTH_REQUIRED, message="OAuth required"
                    )
                    return

            # Preflight approval for credentials-ready tools. Existing
            # approved/denied interventions are reused on resume.
            approval_required: list[ToolApproval] = []
            to_review: list[ToolUseBlockParam] = []
            for tool_call in tool_calls:
                if tool_call["id"] in parse_errors_by_tool_call_id:
                    continue
                if not registry.requires_approval(tool_call["name"]):
                    continue
                if tool_call["id"] in oauth_required_ids:
                    continue
                approval = approval_interventions_by_tool_call_id.get(tool_call["id"])
                if approval is None:
                    problem = await registry.input_problem(
                        tool_call["name"], tool_call["input"], context
                    )
                    if problem is not None:
                        parse_errors_by_tool_call_id[tool_call["id"]] = (
                            ToolResultBlockParam(
                                type="tool_result",
                                tool_use_id=tool_call["id"],
                                content=[{"type": "text", "text": problem}],
                                is_error=True,
                            )
                        )
                        continue
                    to_review.append(tool_call)
                elif approval.status == ToolApprovalStatus.PENDING:
                    approval_required.append(approval)

            decisions: dict[str, ApprovalDecision] = {}
            if to_review and approval_reviewer is not None:
                decisions = await approval_reviewer.review(to_review, registry)
                if await is_run_cancelled(redis_client, chat_id):
                    logger.info(f"Run cancelled during approval review for {chat_id}")
                    break

            automatically_approved: set[str] = set()
            for tool_call in to_review:
                decision = decisions.get(tool_call["id"])
                source = registry.tool_call_source(tool_call["name"])
                if (
                    decision is not None
                    and decision.approved_by is not None
                    and source is not None
                ):
                    approval = await approvals_repo.create_automatic(
                        chat_id=chat_id,
                        user_id=chat_user_id,
                        tool_name=tool_call["name"],
                        tool_input=tool_call["input"],
                        tool_call_id=tool_call["id"],
                        source_id=source.source_id,
                        source_type=source.source_type,
                        action_name=source.action_name,
                        agent_run_id=agent_run_id,
                        approval_source=decision.approved_by,
                        review_reason=decision.reason,
                    )
                    automatically_approved.add(approval.id)
                    yield sse_event("tool_approved", automatic_approval_event(approval))
                else:
                    approval = await approvals_repo.create_pending(
                        chat_id=chat_id,
                        user_id=chat_user_id,
                        tool_name=tool_call["name"],
                        tool_input=tool_call["input"],
                        tool_call_id=tool_call["id"],
                        approval_type=ToolApprovalType.APPROVAL,
                        source_id=source.source_id if source is not None else None,
                        source_type=source.source_type if source is not None else None,
                        agent_run_id=agent_run_id,
                        action_name=(
                            source.action_name
                            if source is not None
                            and approval_reviewer is not None
                            and can_skip_approval(source)
                            else None
                        ),
                        review_reason=decision.reason if decision is not None else None,
                    )
                    approval_required.append(approval)
                approval_interventions_by_tool_call_id[tool_call["id"]] = approval

            tool_results: list[ToolResultBlockParam] = []
            completed_intervention_ids: set[str] = set()
            for tool_call in tool_calls:
                parse_error = parse_errors_by_tool_call_id.get(tool_call["id"])
                if parse_error is not None:
                    tool_results.append(parse_error)
                    continue
                normal_intervention = approval_interventions_by_tool_call_id.get(
                    tool_call["id"]
                )
                if (
                    normal_intervention is not None
                    and normal_intervention.status == ToolApprovalStatus.PENDING
                ):
                    continue
                if tool_call["id"] in oauth_required_ids:
                    continue
                if (
                    normal_intervention is not None
                    and normal_intervention.status == ToolApprovalStatus.DENIED
                ):
                    tool_results.append(
                        ToolResultBlockParam(
                            type="tool_result",
                            tool_use_id=tool_call["id"],
                            content=[
                                {
                                    "type": "text",
                                    "text": (
                                        "The user skipped the question without answering."
                                        if tool_call["name"] == ASK_USER_TOOL_NAME
                                        else "The user denied approval for this tool call."
                                    ),
                                }
                            ],
                            is_error=True,
                        )
                    )
                    completed_intervention_ids.add(normal_intervention.id)
                    continue

                result: ToolResult | None = None
                async for item in execute_tool_with_progress(
                    registry,
                    tool_call,
                    dataclasses.replace(context, approval=normal_intervention),
                    subagents.progress if subagents is not None else None,
                ):
                    if isinstance(item, ToolResult):
                        result = item
                    else:
                        yield item
                if result is None:
                    raise RuntimeError(f"Tool {tool_call['name']} returned no result")
                if result.pending_approvals:
                    for pending in result.pending_approvals:
                        if pending.approval_type == ToolApprovalType.OAUTH:
                            oauth_required.append(pending)
                        else:
                            approval_required.append(pending)
                    continue
                if result.oauth_required is not None:
                    payload = result.oauth_required
                    oauth_intervention = oauth_interventions_by_tool_call_id.get(
                        tool_call["id"]
                    )
                    if oauth_intervention is None:
                        oauth_intervention = await approvals_repo.create_pending(
                            chat_id=chat_id,
                            user_id=chat_user_id,
                            tool_name=tool_call["name"],
                            tool_input=tool_call["input"],
                            tool_call_id=tool_call["id"],
                            approval_type=ToolApprovalType.OAUTH,
                            source_id=payload.source_id,
                            source_type=payload.source_type,
                            provider=payload.provider,
                            oauth_start_url=payload.oauth_start_url,
                            agent_run_id=agent_run_id,
                        )
                        oauth_interventions_by_tool_call_id[tool_call["id"]] = (
                            oauth_intervention
                        )
                    elif oauth_intervention.status == ToolApprovalStatus.APPROVED:
                        await approvals_repo.update_status(
                            oauth_intervention.id,
                            ToolApprovalStatus.PENDING,
                            chat_user_id,
                        )

                    oauth_required.append(oauth_intervention)
                    continue

                tool_results.append(
                    ToolResultBlockParam(
                        type="tool_result",
                        tool_use_id=tool_call["id"],
                        content=result.content,
                        is_error=result.is_error,
                    )
                )
                if (
                    normal_intervention is not None
                    and normal_intervention.id not in automatically_approved
                ):
                    completed_intervention_ids.add(normal_intervention.id)
                oauth_intervention = oauth_interventions_by_tool_call_id.get(
                    tool_call["id"]
                )
                if oauth_intervention is not None:
                    completed_intervention_ids.add(oauth_intervention.id)

            if tool_results:
                # Exactly one result per tool_call_id: a resumed call's real
                # result replaces any synthetic interrupted placeholder for the
                # same id instead of being appended alongside it.
                conversation_messages = strip_synthetic_interrupted_results(
                    conversation_messages,
                    {result["tool_use_id"] for result in tool_results},
                )
                tool_result_message: MessageParam = {
                    "role": "user",
                    "content": tool_results,
                }
                conversation_messages.append(tool_result_message)
                for tool_result in tool_results:
                    yield sse_event("message", tool_result)
                yield sse_event("save_message", tool_result_message)
                for approval_id in completed_intervention_ids:
                    await approvals_repo.update_status(
                        approval_id, ToolApprovalStatus.COMPLETED, chat_user_id
                    )

            blocked_for_intervention = [
                *approval_required,
                *oauth_required,
            ]
            queued_entries = await _queued_steering_messages(steering_redis, chat_id)
            if blocked_for_intervention and not queued_entries:
                if await _close_without_steering(steering_redis, chat_id):
                    queued_entries = []
                else:
                    queued_entries = await _queued_steering_messages(
                        steering_redis, chat_id
                    )
            if queued_entries and blocked_for_intervention:
                answered_ids = {
                    result_id
                    for message in conversation_messages
                    for result_id in tool_result_ids(message)
                }
                superseded_results = await _superseded_results(
                    tool_calls,
                    blocked_for_intervention,
                    answered_ids,
                    chat_id=chat_id,
                    agent_run_id=agent_run_id,
                    resolved_by=chat_user_id,
                )
                if superseded_results:
                    superseded_message: MessageParam = {
                        "role": "user",
                        "content": superseded_results,
                    }
                    conversation_messages.append(superseded_message)
                    for result in superseded_results:
                        yield sse_event("message", result)
                    yield sse_event("save_message", superseded_message)
                for intervention in blocked_for_intervention:
                    await approvals_repo.update_status(
                        intervention.id, ToolApprovalStatus.EXPIRED, chat_user_id
                    )
                async for steering_event in inject_steering(queued_entries):
                    yield steering_event
                continue

            if blocked_for_intervention:
                paused_for_user = True
                if oauth_required:
                    for oauth_intervention in oauth_required:
                        yield sse_event(
                            "oauth_required",
                            oauth_event_from_approval(oauth_intervention),
                        )
                    yield end_of_stream(
                        EndOfStreamReason.OAUTH_REQUIRED, message="OAuth required"
                    )
                else:
                    yield sse_event(
                        "approval_required",
                        approval_required_event(approval_required, tool_use_blocks),
                    )
                    yield end_of_stream(
                        EndOfStreamReason.APPROVAL_REQUIRED,
                        message="Approval required",
                    )
                return

            queued_entries = await _queued_steering_messages(steering_redis, chat_id)
            if queued_entries:
                async for steering_event in inject_steering(queued_entries):
                    yield steering_event
        else:
            hit_iteration_limit = True

        if subagents is not None:
            # Whatever ended the turn, nothing may keep running unseen.
            await subagents.stop_all()
            await subagents.end_paused()
            for frame in _drain_progress(subagents):
                yield frame

        if hit_iteration_limit:
            error = IterationLimitError()
            yield save_error_sse(error)
            yield stream_error_sse(error)
            return

        if memory is not None:
            await notify_chat_finished(
                memory.provider, chat_user_id, chat_id, project_id
            )
        yield end_of_stream(EndOfStreamReason.COMPLETED, message="Stream ended")

    except asyncio.CancelledError:
        if active_stream is not None:
            await _close_active_stream(active_stream)
        logger.info(f"Stream cancelled for chat {chat_id}")
        if not content_blocks_finalized:
            partial = partial_assistant_message(content_blocks)
            if partial is not None:
                conversation_messages.append(partial)
                yield f"event: save_message\ndata: {json.dumps(partial)}\n\n"
        raise
    except GeneratorExit:
        if active_stream is not None:
            await _close_active_stream(active_stream)
        raise
    except Exception as e:
        if active_stream is not None:
            await _close_active_stream(active_stream)
        logger.error(f"Failed to generate AI response with tools: {e}", exc_info=True)
        partial = None
        if not content_blocks_finalized:
            partial = partial_assistant_message(content_blocks)
            if partial is not None:
                conversation_messages.append(partial)
        # Persist the failed turn even when the assistant row was already
        # finalized (e.g. an exception raised during tool preflight/execution
        # after the tool-call content was saved): ``persist_and_transform``
        # creates a dedicated error row for it under the current parent.
        yield save_error_sse(e, partial_message=partial)
        yield stream_error_sse(e)
    finally:
        if subagents is not None:
            await subagents.stop_all()
            if not paused_for_user:
                await subagents.end_paused()
