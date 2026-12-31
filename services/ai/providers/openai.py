"""
OpenAI Provider — streams responses and normalizes them to Anthropic MessageStreamEvent format.

Uses the OpenAI Responses API (client.responses.create).
"""

import hashlib
import json
import logging
from collections.abc import AsyncGenerator
from typing import Any, ClassVar

from anthropic.types import (
    InputJSONDelta,
    Message,
    MessageDeltaUsage,
    RawContentBlockDeltaEvent,
    RawContentBlockStartEvent,
    RawContentBlockStopEvent,
    RawMessageDeltaEvent,
    RawMessageStartEvent,
    RawMessageStopEvent,
    TextBlock,
    TextDelta,
    ToolUseBlock,
    Usage,
)
from anthropic.types.message_stream_event import MessageStreamEvent
from anthropic.types.raw_message_delta_event import Delta
from openai import APIStatusError, AsyncOpenAI
from openai.types.responses import ResponseUsage

from . import LLMProvider, TokenUsage
from .anthropic_message_adapter import extract_text_document
from .types import ProviderError, ProviderType


def _openai_status_code(e: BaseException) -> int | None:
    return e.status_code if isinstance(e, APIStatusError) else None


def _openai_error_code(e: BaseException) -> str | None:
    code = getattr(e, "code", None)
    if isinstance(code, str):
        return code
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            body_code = error.get("code")
            if isinstance(body_code, str):
                return body_code
    return None


def _openai_context_overflow(e: BaseException) -> bool:
    return _openai_error_code(e) == "context_length_exceeded"


logger = logging.getLogger(__name__)

MIN_REASONING_OUTPUT_TOKENS = 1024


def _is_reasoning_model(model: str) -> bool:
    normalized = model.lower()
    return normalized.startswith(("gpt-5", "o1", "o3", "o4"))


def _effective_max_output_tokens(model: str, max_tokens: int) -> int:
    if _is_reasoning_model(model):
        return max(max_tokens, MIN_REASONING_OUTPUT_TOKENS)
    return max_tokens


def _lowest_reasoning_effort(model: str) -> str:
    # gpt-5.1 and later accept "none"; the original gpt-5 family stops at
    # "minimal" and the o-series at "low".
    normalized = model.lower()
    if normalized.startswith("gpt-5."):
        return "none"
    if normalized.startswith("gpt-5"):
        return "minimal"
    return "low"


def _allows_extra_fields(schema: Any) -> bool:
    if isinstance(schema, dict):
        return bool(schema.get("additionalProperties")) or any(
            _allows_extra_fields(value) for value in schema.values()
        )
    if isinstance(schema, list):
        return any(_allows_extra_fields(item) for item in schema)
    return False


def _convert_tools_to_openai(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Anthropic tool schema to OpenAI Responses API function-calling format (flat)."""
    converted: list[dict[str, Any]] = []
    for tool in tools:
        function = {
            "type": "function",
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool["input_schema"],
        }
        # The Responses API turns on strict mode when it can, and strict mode
        # doesn't allow fields that the schema leaves out.
        if _allows_extra_fields(tool["input_schema"]):
            function["strict"] = False
        converted.append(function)
    return converted


def _split_input_tokens(resp_usage: ResponseUsage) -> tuple[int, int | None]:
    """(uncached input tokens, cached input tokens) for one response. Cached is
    None when the response doesn't report it.

    OpenAI's input_tokens includes the cached tokens. Omni's usage ledger, like
    Anthropic, counts input_tokens as only the uncached input, so the cached
    part is taken out here instead of being counted twice.
    """
    details = getattr(resp_usage, "input_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) if details is not None else None
    total = getattr(resp_usage, "input_tokens", 0) or 0
    return max(total - (cached or 0), 0), cached


class OpenAIProvider(LLMProvider):
    """Provider for OpenAI API (GPT-4, etc.) using the Responses API."""

    provider_type: ClassVar[ProviderType] = ProviderType.OPENAI
    sends_prompt_cache_key: bool = True

    def __init__(self, api_key: str, model: str):
        self.client = AsyncOpenAI(api_key=api_key)
        self.model = model
        self.model_name = model

    async def stream_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        messages: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
        *,
        model: str | None = None,
    ) -> AsyncGenerator[MessageStreamEvent, None]:
        """Stream response from OpenAI Responses API, yielding Anthropic-compatible MessageStreamEvents."""
        stream = None
        try:
            active_model = model or self.model
            input_items = self._convert_messages(
                messages or [{"role": "user", "content": prompt}]
            )
            # A developer message keeps the system prompt in the cached prefix.
            # On newer models, top-level `instructions` is placed after the
            # input and is never cached.
            if system_prompt:
                input_items.insert(0, {"role": "developer", "content": system_prompt})

            request_params: dict[str, Any] = {
                "model": active_model,
                "input": input_items,
                "stream": True,
            }
            # OpenAI routes requests with the same key to the same cache
            # machines. Without one, identical prefixes often miss the cache.
            if system_prompt and self.sends_prompt_cache_key:
                digest = hashlib.sha256(system_prompt.encode()).hexdigest()
                request_params["prompt_cache_key"] = f"omni-{digest[:32]}"
            if max_tokens is not None:
                request_params["max_output_tokens"] = _effective_max_output_tokens(
                    active_model, max_tokens
                )

            if tools:
                request_params["tools"] = _convert_tools_to_openai(tools)
                logger.info(
                    f"Sending request with {len(tools)} tools: {[t['name'] for t in tools]}"
                )

            logger.info(
                f"Model: {active_model}, Input items: {len(input_items)}, Max tokens: {request_params.get('max_output_tokens')}"
            )

            stream = await self.client.responses.create(**request_params)

            text_started = False
            current_text_index = 0
            tool_call_indices: dict[str, int] = {}  # item_id -> content block index
            active_tool_blocks: set[int] = set()
            next_block_index = 0

            async for event in stream:
                event_type = event.type

                # Handle response.created — emit message_start with real ID/model
                if event_type == "response.created":
                    resp_usage = getattr(event.response, "usage", None)
                    input_tokens = (
                        _split_input_tokens(resp_usage)[0] if resp_usage else 0
                    )
                    yield RawMessageStartEvent(
                        type="message_start",
                        message=Message(
                            id=event.response.id,
                            type="message",
                            role="assistant",
                            content=[],
                            model=event.response.model,
                            usage=Usage(input_tokens=input_tokens, output_tokens=0),
                        ),
                    )
                    continue

                # Handle text deltas
                if event_type == "response.output_text.delta":
                    if not text_started:
                        current_text_index = next_block_index
                        next_block_index += 1
                        text_started = True
                        yield RawContentBlockStartEvent(
                            type="content_block_start",
                            index=current_text_index,
                            content_block=TextBlock(type="text", text=""),
                        )

                    yield RawContentBlockDeltaEvent(
                        type="content_block_delta",
                        index=current_text_index,
                        delta=TextDelta(type="text_delta", text=event.delta),
                    )

                # Handle tool call start
                elif event_type == "response.output_item.added":
                    item = event.item
                    if item.type == "function_call":
                        if item.id is None:
                            logger.warning(
                                f"Received function_call item with no id (call_id={item.call_id}); skipping tool block"
                            )
                        else:
                            block_index = next_block_index
                            next_block_index += 1
                            tool_call_indices[item.id] = block_index
                            active_tool_blocks.add(block_index)
                            yield RawContentBlockStartEvent(
                                type="content_block_start",
                                index=block_index,
                                content_block=ToolUseBlock(
                                    type="tool_use",
                                    id=item.call_id,
                                    name=item.name,
                                    input={},
                                ),
                            )

                # Handle tool call argument deltas
                elif event_type == "response.function_call_arguments.delta":
                    call_id = event.item_id
                    if call_id in tool_call_indices:
                        yield RawContentBlockDeltaEvent(
                            type="content_block_delta",
                            index=tool_call_indices[call_id],
                            delta=InputJSONDelta(
                                type="input_json_delta",
                                partial_json=event.delta,
                            ),
                        )

                # Handle text block done
                elif event_type == "response.output_text.done":
                    if text_started:
                        yield RawContentBlockStopEvent(
                            type="content_block_stop",
                            index=current_text_index,
                        )
                        text_started = False

                # Handle tool block done
                elif event_type == "response.output_item.done":
                    item = event.item
                    if item.type == "function_call" and item.id in tool_call_indices:
                        block_index = tool_call_indices[item.id]
                        if block_index in active_tool_blocks:
                            yield RawContentBlockStopEvent(
                                type="content_block_stop",
                                index=block_index,
                            )
                            active_tool_blocks.remove(block_index)

                # Handle completion — extract usage
                elif event_type == "response.completed":
                    resp_usage = getattr(event.response, "usage", None)
                    input_tokens, cached_tokens = (
                        _split_input_tokens(resp_usage)
                        if resp_usage is not None
                        else (None, None)
                    )
                    output_tokens = getattr(resp_usage, "output_tokens", 0) or 0
                    yield RawMessageDeltaEvent(
                        type="message_delta",
                        delta=Delta(stop_reason="end_turn"),
                        usage=MessageDeltaUsage(
                            input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            cache_read_input_tokens=cached_tokens,
                        ),
                    )
                    break

                # Handle incomplete response (max_output_tokens exhausted mid-stream)
                elif event_type == "response.incomplete":
                    if text_started:
                        yield RawContentBlockStopEvent(
                            type="content_block_stop", index=current_text_index
                        )
                        text_started = False
                    for block_index in active_tool_blocks:
                        yield RawContentBlockStopEvent(
                            type="content_block_stop", index=block_index
                        )
                    active_tool_blocks.clear()
                    resp_usage = getattr(event.response, "usage", None)
                    incomplete_details = getattr(
                        event.response, "incomplete_details", None
                    )
                    stop_reason = (
                        "max_tokens"
                        if getattr(incomplete_details, "reason", None)
                        == "max_output_tokens"
                        else "end_turn"
                    )
                    if resp_usage:
                        input_tokens, cached_tokens = _split_input_tokens(resp_usage)
                        output_tokens = getattr(resp_usage, "output_tokens", 0) or 0
                        yield RawMessageDeltaEvent(
                            type="message_delta",
                            delta=Delta(stop_reason=stop_reason),
                            usage=MessageDeltaUsage(
                                input_tokens=input_tokens,
                                output_tokens=output_tokens,
                                cache_read_input_tokens=cached_tokens,
                            ),
                        )
                    else:
                        yield RawMessageDeltaEvent(
                            type="message_delta",
                            delta=Delta(stop_reason=stop_reason),
                            usage=MessageDeltaUsage(
                                input_tokens=None,
                                output_tokens=0,
                                cache_read_input_tokens=None,
                            ),
                        )
                    break

                # Handle explicit failure events
                elif event_type == "response.failed":
                    error = getattr(event.response, "error", None)
                    msg = getattr(error, "message", None) or "Response failed"
                    code = getattr(error, "code", None)
                    raise ProviderError(
                        msg,
                        provider_type=self.provider_type,
                        model=model or self.model_name,
                        is_context_overflow=code == "context_length_exceeded",
                    )

                elif event_type == "error":
                    raise RuntimeError(
                        getattr(event, "message", "Unknown stream error")
                    )

            yield RawMessageStopEvent(type="message_stop")

        except ProviderError:
            raise
        except Exception as e:
            logger.error(f"Failed to stream from OpenAI: {str(e)}", exc_info=True)
            raise ProviderError(
                str(e),
                provider_type=self.provider_type,
                model=model or self.model_name,
                status_code=_openai_status_code(e),
                cause=e,
                is_context_overflow=_openai_context_overflow(e),
            ) from e
        finally:
            close_stream = getattr(stream, "close", None)
            if close_stream is not None:
                await close_stream()

    def _convert_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert Anthropic-style messages to OpenAI Responses API input items."""
        input_items: list[dict[str, Any]] = []
        for msg in messages:
            role = msg["role"]
            content = msg.get("content", "")

            if isinstance(content, str):
                input_items.append({"role": role, "content": content})
                continue

            if not isinstance(content, list):
                input_items.append({"role": role, "content": str(content)})
                continue

            # Handle block-based content
            text_parts = []
            tool_calls = []
            tool_results = []

            for block in content:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")

                if block_type == "text":
                    text = block.get("text", "")
                    if text:
                        text_parts.append(text)
                elif block_type == "document" and role == "user":
                    document_text = extract_text_document(block)
                    if document_text is not None:
                        text_parts.append(document_text)
                elif block_type == "tool_use":
                    tool_calls.append(
                        {
                            "type": "function_call",
                            "call_id": block["id"],
                            "name": block["name"],
                            "arguments": (
                                json.dumps(block["input"])
                                if isinstance(block["input"], dict)
                                else str(block["input"])
                            ),
                        }
                    )
                elif block_type == "tool_result":
                    result_content = block.get("content", "")
                    if isinstance(result_content, list):
                        parts = []
                        for rb in result_content:
                            if isinstance(rb, dict):
                                if rb.get("type") == "text":
                                    t = rb.get("text", "")
                                    if t:
                                        parts.append(t)
                                elif rb.get("type") == "search_result":
                                    title = rb.get("title", "")
                                    source = rb.get("source", "")
                                    inner = rb.get("content", [])
                                    inner_text = "\n".join(
                                        ib.get("text", "")
                                        for ib in inner
                                        if isinstance(ib, dict)
                                        and ib.get("type") == "text"
                                    )
                                    parts.append(f"[{title}]({source})\n{inner_text}")
                                elif rb.get("type") == "document":
                                    title = rb.get("title", "")
                                    source = rb.get("source", {})
                                    data = (
                                        source.get("data", "")
                                        if isinstance(source, dict)
                                        else ""
                                    )
                                    parts.append(f"[{title}]\n{data}")
                        result_content = "\n\n".join(parts)
                    tool_results.append(
                        {
                            "type": "function_call_output",
                            "call_id": block.get("tool_use_id", ""),
                            "output": str(result_content),
                        }
                    )

            if role == "assistant":
                if text_parts:
                    input_items.append(
                        {"role": "assistant", "content": "\n".join(text_parts)}
                    )
                for tc in tool_calls:
                    input_items.append(tc)
            elif role == "user" and tool_results:
                if text_parts:
                    input_items.append({"role": role, "content": "\n".join(text_parts)})
                for tr in tool_results:
                    input_items.append(tr)
            else:
                if text_parts:
                    input_items.append({"role": role, "content": "\n".join(text_parts)})

        return input_items

    async def generate_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        *,
        model: str | None = None,
        reasoning: bool = True,
    ) -> tuple[str, TokenUsage]:
        """Generate non-streaming response from OpenAI Responses API."""
        try:
            active_model = model or self.model
            params: dict[str, Any] = {
                "model": active_model,
                "input": prompt,
                "stream": False,
            }
            effort: str | None = None
            if not reasoning and _is_reasoning_model(active_model):
                effort = _lowest_reasoning_effort(active_model)
                params["reasoning"] = {"effort": effort}
            if max_tokens is not None:
                # Reasoning models spend max_output_tokens on their reasoning
                # chain before writing any visible text, so leave them room
                # unless they won't reason at all.
                params["max_output_tokens"] = (
                    max_tokens
                    if effort == "none"
                    else _effective_max_output_tokens(active_model, max_tokens)
                )

            response = await self.client.responses.create(**params)

            usage = TokenUsage()
            resp_usage = getattr(response, "usage", None)
            if resp_usage:
                input_tokens, cached_tokens = _split_input_tokens(resp_usage)
                usage = TokenUsage(
                    input_tokens=input_tokens,
                    output_tokens=getattr(resp_usage, "output_tokens", 0) or 0,
                    cache_read_tokens=cached_tokens or 0,
                )

            status = getattr(response, "status", None)
            if status == "incomplete":
                raise Exception(
                    f"Response was incomplete (max_output_tokens={params.get('max_output_tokens')} exhausted)"
                )
            if status == "failed":
                error = getattr(response, "error", None)
                msg = getattr(error, "message", None) or "Response failed"
                raise Exception(msg)
            if status == "cancelled":
                raise Exception("Response was cancelled")

            content = response.output_text
            if not content:
                raise Exception("Empty response from OpenAI")

            return content, usage

        except Exception as e:
            logger.error(f"Failed to generate response: {str(e)}")
            raise ProviderError(
                str(e),
                provider_type=self.provider_type,
                model=model or self.model_name,
                status_code=_openai_status_code(e),
                cause=e,
                is_context_overflow=_openai_context_overflow(e),
            ) from e

    async def health_check(
        self,
        *,
        model: str | None = None,
    ) -> bool:
        """Check if OpenAI API is accessible."""
        try:
            active_model = model or self.model
            await self.client.responses.create(
                model=active_model,
                input="Hello",
                max_output_tokens=_effective_max_output_tokens(active_model, 16),
                stream=False,
            )
            return True
        except Exception:
            return False
