"""
AWS Bedrock Provider for Claude models.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, ClassVar, cast

import boto3
from anthropic import APIStatusError
from anthropic import AsyncAnthropicBedrock as AnthropicBedrock
from anthropic.types import (
    CitationCharLocation,
    CitationContentBlockLocation,
    CitationPageLocation,
    CitationsDelta,
    ContentBlockDeltaEvent,
    ContentBlockStartEvent,
    ContentBlockStopEvent,
    InputJSONDelta,
    Message,
    MessageDeltaEvent,
    MessageDeltaUsage,
    MessageParam,
    RawContentBlockDeltaEvent,
    RawContentBlockStartEvent,
    RawContentBlockStopEvent,
    RawMessageDeltaEvent,
    RawMessageStartEvent,
    RawMessageStopEvent,
    TextBlock,
    TextBlockParam,
    TextDelta,
    ToolParam,
    ToolUseBlock,
    Usage,
)
from anthropic.types.message_stream_event import MessageStreamEvent
from anthropic.types.raw_message_delta_event import Delta
from botocore.exceptions import ClientError

from config import DEFAULT_MAX_TOKENS
from outbound import checked_region
from . import LLMProvider, TokenUsage
from .anthropic_message_adapter import (
    build_messages_for_anthropic_api,
    extract_text_document,
)
from .prompt_cache import (
    bedrock_claude_supports_prompt_caching,
    bedrock_nova_supports_prompt_caching,
    with_anthropic_cache_breakpoints,
)
from .stream_utils import (
    FINAL_USAGE_DRAIN_SECONDS,
    bounded_cleanup,
    bounded_task,
)
from .types import ProviderError, ProviderType

logger = logging.getLogger(__name__)

_STREAM_END = object()


def _next_stream_item(iterator: Any) -> Any:
    """Read one sync stream item without propagating StopIteration via a Future."""
    try:
        return next(iterator)
    except StopIteration:
        return _STREAM_END


@dataclass(frozen=True)
class _ConverseUsage:
    """Converse token usage. inputTokens excludes cache reads and writes."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @classmethod
    def from_response(cls, usage: dict[str, Any]) -> "_ConverseUsage":
        return cls(
            input_tokens=usage.get("inputTokens", 0),
            output_tokens=usage.get("outputTokens", 0),
            cache_read_tokens=usage.get("cacheReadInputTokens", 0),
            cache_write_tokens=usage.get("cacheWriteInputTokens", 0),
        )


def sanitize_document_name(name: str) -> str:
    """
    Sanitize document name for AWS Bedrock requirements.

    AWS Bedrock rules:
    - Only alphanumeric characters, whitespace, hyphens, parentheses, and square brackets allowed
    - No more than one consecutive whitespace character

    Args:
        name: The original document name

    Returns:
        Sanitized document name that meets AWS Bedrock requirements
    """
    import re

    if not name:
        return "untitled document"

    # Replace any character that's not alphanumeric, whitespace, hyphen, parentheses, or square brackets
    # with a space (spaces are allowed, underscores are not)
    sanitized = re.sub(r"[^\w\s\-\(\)\[\]]", " ", name)

    # Replace multiple consecutive whitespace characters with a single space
    sanitized = re.sub(r"\s+", " ", sanitized)

    # Trim leading/trailing whitespace
    sanitized = sanitized.strip()

    # If the result is empty after sanitization, provide a default name
    if not sanitized:
        return "untitled document"

    # Cap length at 255 characters to be safe
    if len(sanitized) > 255:
        sanitized = sanitized[:255].rstrip()

    return sanitized


class BedrockProvider(LLMProvider):
    """Provider for AWS Bedrock Claude models."""

    provider_type: ClassVar[ProviderType] = ProviderType.BEDROCK
    MODEL_FAMILIES = ["anthropic", "amazon"]

    @property
    def supports_citations(self) -> bool:
        return self.model_family == "anthropic"

    @property
    def requires_max_tokens(self) -> bool:
        return self.model_family == "anthropic"

    def __init__(self, model_id: str, region_name: str | None = None):
        self.model_id = model_id
        self.model_name = model_id
        self.model_family = self._determine_model_family(model_id)
        self.region_name = checked_region(region_name) if region_name else None

        if self.model_family == "anthropic":
            self.client = (
                AnthropicBedrock(aws_region=region_name)
                if region_name
                else AnthropicBedrock()
            )
        else:
            self.client = boto3.client("bedrock-runtime", region_name=region_name)

    def _to_provider_error(
        self, e: Exception, model: str | None = None
    ) -> ProviderError:
        is_context_overflow = False
        if isinstance(e, ClientError):
            error = e.response.get("Error", {})
            code = error.get("Code", "Unknown")
            message = error.get("Message", str(e))
            status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            body = f"{code}: {message}"
            is_context_overflow = (
                code == "ValidationException"
                and message == "Input is too long for requested model."
            )
        else:
            body = str(e)
            status = e.status_code if isinstance(e, APIStatusError) else None
            is_context_overflow = isinstance(e, APIStatusError) and e.status_code == 413
        return ProviderError(
            body,
            provider_type=self.provider_type,
            model=model or self.model_name,
            status_code=status,
            cause=e,
            is_context_overflow=is_context_overflow,
        )

    def _determine_model_family(self, model_id: str) -> str:
        """Determine the model family from the model ID."""
        for family in self.MODEL_FAMILIES:
            if family in model_id.lower():
                return family
        raise ValueError(f"Unknown model family for model ID: {model_id}")

    def _adapt_messages_for_amazon_models(
        self, messages: list[MessageParam]
    ) -> list[dict[str, Any]]:
        """Adapt messages to the format expected by Amazon Bedrock models."""
        adapted_messages = []
        for msg in messages:
            content = msg.get("content", [])
            if isinstance(content, str):
                adapted_messages.append(
                    {"role": msg["role"], "content": [{"text": content}]}
                )
            else:
                adapted_blocks = []
                for block in content:
                    if isinstance(block, dict):
                        # Handle TextBlockParam, ToolUseBlockParam, ToolResultBlockParam, etc.
                        if block["type"] == "text":
                            adapted_blocks.append({"text": block["text"]})
                        elif block["type"] == "document" and msg["role"] == "user":
                            document_text = extract_text_document(block)
                            if document_text is not None:
                                adapted_blocks.append({"text": document_text})
                        elif block["type"] == "tool_use":
                            adapted_blocks.append(
                                {
                                    "toolUse": {
                                        "toolUseId": block["id"],
                                        "name": block["name"],
                                        "input": block["input"],
                                    }
                                }
                            )
                        elif block["type"] == "tool_result":
                            # We only expected SearchResultBlockParam here for now
                            search_result_blocks = []
                            for content_block in block.get("content", []):
                                if isinstance(content_block, str):
                                    search_result_blocks.append({"text": content_block})
                                elif isinstance(content_block, dict):
                                    if content_block["type"] == "text":
                                        search_result_blocks.append(
                                            {"text": content_block["text"]}
                                        )
                                    elif content_block["type"] == "search_result":
                                        search_result_blocks.append(
                                            {
                                                "document": {
                                                    "format": "txt",  # TODO: map actual format if available
                                                    "name": sanitize_document_name(
                                                        content_block["title"]
                                                    ),
                                                    "source": {
                                                        "bytes": "\n".join(
                                                            p["text"]
                                                            for p in content_block[
                                                                "content"
                                                            ]
                                                            if "text" in p
                                                        )
                                                    },
                                                    "citations": {
                                                        "enabled": False  # Citations are not supported on tool result documents on Amazon models yet
                                                    },
                                                }
                                            }
                                        )
                                    elif content_block["type"] == "document":
                                        source = content_block.get("source", {})
                                        data = (
                                            source.get("data", "")
                                            if isinstance(source, dict)
                                            else ""
                                        )
                                        title = content_block.get("title", "")
                                        search_result_blocks.append(
                                            {
                                                "document": {
                                                    "format": "txt",
                                                    "name": sanitize_document_name(
                                                        title or "document"
                                                    ),
                                                    "source": {"bytes": data},
                                                    "citations": {"enabled": False},
                                                }
                                            }
                                        )

                            if len(search_result_blocks) == 0:
                                # We need to let the model know that no results were found
                                search_result_blocks.append(
                                    {"text": "No search results found."}
                                )

                            adapted_blocks.append(
                                {
                                    "toolResult": {
                                        "toolUseId": block["tool_use_id"],
                                        "content": search_result_blocks[
                                            :5
                                        ],  # Amazon does not support more than 5 documenrs in a single request
                                    }
                                }
                            )
                    else:
                        # Handle all types that come under ContentBlock: TextBlock, ToolUseBlock, etc.
                        if block.type == "text":
                            adapted_blocks.append({"text": block.text})
                        elif block.type == "tool_use":
                            adapted_blocks.append(
                                {
                                    "toolUse": {
                                        "toolUseId": block.id,
                                        "name": block.name,
                                        "input": block.input,
                                    }
                                }
                            )

                adapted_messages.append(
                    {"role": msg["role"], "content": adapted_blocks}
                )

        return adapted_messages

    def _dedupe_documents(self, messages: list[dict[str, Any]]):
        """Amazon Bedrock API does not support requests where the same document appears multiple times.

        So we need to deduplicate documents in the messages. We go through the messages in reverse order, keeping track of seen document names in
        tool result blocks.
        If we see a document name again, we remove it from the message content.
        """

        seen_documents = set()
        deduped_messages = []
        for msg in reversed(messages):
            if "content" in msg:
                deduped_content = []
                for block in msg["content"]:
                    if "toolResult" in block:
                        tool_result = block["toolResult"]
                        deduped_tool_result_content = []
                        for content_block in tool_result.get("content", []):
                            if "document" in content_block:
                                doc_name = content_block["document"]["name"]
                                if doc_name not in seen_documents:
                                    seen_documents.add(doc_name)
                                    deduped_tool_result_content.append(content_block)
                                else:
                                    logger.debug(
                                        f"[BEDROCK-AMAZON] Deduplicating document '{doc_name}' in tool result"
                                    )
                            else:
                                deduped_tool_result_content.append(content_block)
                        if deduped_tool_result_content:
                            tool_result["content"] = deduped_tool_result_content
                            deduped_content.append(block)
                    else:
                        deduped_content.append(block)
                msg["content"] = deduped_content
            deduped_messages.append(msg)

    def _limit_documents(self, messages: list[dict[str, Any]], max_documents: int = 5):
        """Limit the number of documents in tool result blocks to the specified maximum.

        Amazon Bedrock API supports a maximum of 5 documents in total, across all content blocks in all messages
        This function goes through the messages and limits the number of documents accordingly.
        It preferentially keeps documents in the later messages, removing documents from earlier messages first.
        """

        document_count = 0
        for msg in reversed(messages):
            if "content" in msg:
                limited_content = []
                for block in msg["content"]:
                    if "toolResult" in block:
                        tool_result = block["toolResult"]
                        limited_tool_result_content = []
                        for content_block in tool_result.get("content", []):
                            if "document" in content_block:
                                if document_count < max_documents:
                                    document_count += 1
                                    limited_tool_result_content.append(content_block)
                                else:
                                    logger.debug(
                                        f"[BEDROCK-AMAZON] Limiting documents to {max_documents}, removing document '{content_block['document']['name']}'"
                                    )
                            else:
                                limited_tool_result_content.append(content_block)
                        # The toolResult must stay even when all its documents go:
                        # Bedrock rejects a toolUse that has no matching toolResult.
                        tool_result["content"] = limited_tool_result_content or [
                            {"text": "<Documents removed to meet API limits>"}
                        ]
                    limited_content.append(block)

                if not limited_content:
                    limited_content = [
                        {"text": "<Documents removed to meet API limits>"}
                    ]

                msg["content"] = limited_content

    def _adapt_tools_for_amazon_models(
        self, tools: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Adapt tools to the format expected by Amazon Bedrock models."""
        adapted_tools = []
        for tool in tools:
            adapted_tool = {
                "toolSpec": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "inputSchema": {"json": tool["input_schema"]},
                }
            }
            adapted_tools.append(adapted_tool)
        return adapted_tools

    def _convert_response_to_anthropic_events(
        self, event: dict[str, Any]
    ) -> MessageStreamEvent | None:
        """Convert Bedrock streaming response to Anthropic MessageStreamEvent format."""
        if "messageStart" in event:
            return RawMessageStartEvent(
                type="message_start",
                message=Message(
                    id=str(time.time_ns()),
                    type="message",
                    role="assistant",
                    content=[],
                    model=self.model_id,
                    usage=Usage(input_tokens=0, output_tokens=0),
                ),
            )
        elif "contentBlockStart" in event:
            content_block_start = event["contentBlockStart"]["start"]
            return RawContentBlockStartEvent(
                type="content_block_start",
                index=event["contentBlockStart"]["contentBlockIndex"],
                content_block=(
                    ToolUseBlock(
                        type="tool_use",
                        id=content_block_start["toolUse"]["toolUseId"],
                        name=content_block_start["toolUse"]["name"],
                        input={},
                    )
                    if "toolUse" in content_block_start
                    else TextBlock(type="text", text="")
                ),
            )
        elif "contentBlockDelta" in event:
            content_block_delta = event["contentBlockDelta"]["delta"]
            if "text" in content_block_delta:
                return RawContentBlockDeltaEvent(
                    type="content_block_delta",
                    index=event["contentBlockDelta"]["contentBlockIndex"],
                    delta=TextDelta(
                        type="text_delta", text=content_block_delta["text"]
                    ),
                )
            elif "toolUse" in content_block_delta:
                return RawContentBlockDeltaEvent(
                    type="content_block_delta",
                    index=event["contentBlockDelta"]["contentBlockIndex"],
                    delta=InputJSONDelta(
                        type="input_json_delta",
                        partial_json=content_block_delta["toolUse"]["input"],
                    ),
                )
            elif "citation" in content_block_delta:
                citation_block = content_block_delta["citation"]
                citation_loc = citation_block["location"]

                citation = None
                if "documentChar" in citation_loc:
                    citation = CitationCharLocation(
                        type="char_location",
                        document_index=citation_loc["documentChar"]["documentIndex"],
                        start_char_index=citation_loc["documentChar"]["start"],
                        end_char_index=citation_loc["documentChar"]["end"],
                        cited_text=citation_block["sourceContent"][0][
                            "text"
                        ],  # TODO: handle multiple source contents
                    )
                elif "documentPage" in citation_loc:
                    citation = CitationPageLocation(
                        type="page_location",
                        document_index=citation_loc["documentPage"]["documentIndex"],
                        start_page_number=citation_loc["documentPage"]["start"],
                        end_page_number=citation_loc["documentPage"]["end"],
                        cited_text=citation_block["sourceContent"][0][
                            "text"
                        ],  # TODO: handle multiple source contents
                    )
                elif "documentChunk" in citation_loc:
                    citation = CitationContentBlockLocation(
                        type="content_block_location",
                        document_index=citation_loc["documentChunk"]["documentIndex"],
                        start_block_index=citation_loc["documentChunk"]["start"],
                        end_block_index=citation_loc["documentChunk"]["end"],
                        cited_text=citation_block["sourceContent"][0][
                            "text"
                        ],  # TODO: handle multiple source contents
                    )

                if citation is None:
                    logger.debug(
                        f"[BEDROCK] Skipping unknown citation location type: {list(citation_loc.keys())}"
                    )
                    return RawContentBlockDeltaEvent(
                        type="content_block_delta",
                        index=event["contentBlockDelta"]["contentBlockIndex"],
                        delta=TextDelta(
                            type="text_delta", text=""
                        ),  # Placeholder empty delta
                    )

                return RawContentBlockDeltaEvent(
                    type="content_block_delta",
                    index=event["contentBlockDelta"]["contentBlockIndex"],
                    delta=CitationsDelta(type="citations_delta", citation=citation),
                )
        elif "contentBlockStop" in event:
            content_block_stop = event["contentBlockStop"]
            return RawContentBlockStopEvent(
                type="content_block_stop",
                index=content_block_stop["contentBlockIndex"],
            )
        elif "metadata" in event:
            usage_data = event["metadata"].get("usage", {})
            input_tokens = usage_data.get("inputTokens", 0)
            output_tokens = usage_data.get("outputTokens", 0)
            return RawMessageDeltaEvent(
                type="message_delta",
                delta=Delta(stop_reason=None),
                usage=MessageDeltaUsage(
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                ),
            )
        elif "messageStop" in event:
            return RawMessageStopEvent(type="message_stop")

        logger.debug(f"[BEDROCK] Skipping unknown event type: {list(event.keys())}")
        return None

    async def stream_response(
        self,
        prompt: str,
        messages: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        system_prompt: str | None = None,
        *,
        model: str | None = None,
    ) -> AsyncGenerator[MessageStreamEvent, None]:
        """Stream response from AWS Bedrock models."""
        stream = None
        event_stream = None
        event_stream_closed = False
        iterator = None
        pending_read_task: asyncio.Task[Any] | None = None
        try:
            active_model = model or self.model_id
            if self.model_family == "anthropic":
                msg_list: list[MessageParam] = (
                    build_messages_for_anthropic_api(cast(list[MessageParam], messages))
                    if messages
                    else [{"role": "user", "content": prompt}]
                )
                system: str | list[TextBlockParam] | None = system_prompt or None
                if bedrock_claude_supports_prompt_caching(active_model):
                    cached = with_anthropic_cache_breakpoints(
                        msg_list, cast(list[ToolParam] | None, tools), system_prompt
                    )
                    msg_list = cached.messages
                    tools = cast(list[dict[str, Any]] | None, cached.tools)
                    system = cached.system

                request_params: dict[str, Any] = {
                    "model": active_model,
                    "messages": msg_list,
                    "max_tokens": max_tokens or DEFAULT_MAX_TOKENS,
                    "stream": True,
                }

                # Add tools if provided
                if tools:
                    request_params["tools"] = tools
                    logger.info(
                        f"[BEDROCK] Sending request with {len(tools)} tools: {[t['name'] for t in tools]}"
                    )
                else:
                    logger.info(f"[BEDROCK] Sending request without tools")

                logger.info(
                    f"[BEDROCK] Model: {active_model}, Messages: {len(msg_list)}, Max tokens: {request_params['max_tokens']}"
                )
                logger.debug(
                    f"[BEDROCK] Full request body: {json.dumps({k: v for k, v in request_params.items() if k != 'messages'}, indent=2)}"
                )
                logger.debug(f"[BEDROCK] Messages: {json.dumps(msg_list, indent=2)}")

                # Invoke with streaming response
                logger.info(
                    f"[BEDROCK] Invoking model {active_model} with streaming response"
                )

                if system:
                    request_params["system"] = system

                stream = await self.client.messages.create(**request_params)

                logger.info(
                    f"[BEDROCK] Stream created successfully, starting to process events"
                )
                event_count = 0
                async for event in stream:
                    event_count += 1
                    logger.debug(f"[ANTHROPIC] Event {event_count}: {event.type}")
                    if event.type == "content_block_start":
                        logger.info(
                            f"[ANTHROPIC] Content block start: type={event.content_block.type}"
                        )
                        if event.content_block.type == "tool_use":
                            logger.info(
                                f"[ANTHROPIC] Tool use started: {event.content_block.name} (id: {event.content_block.id}) (input: {json.dumps(event.content_block.input)})"
                            )
                    elif event.type == "content_block_delta":
                        if event.delta.type == "text_delta":
                            logger.debug(
                                f"[ANTHROPIC] Text delta: '{event.delta.text}'"
                            )
                        elif event.delta.type == "input_json_delta":
                            logger.debug(
                                f"[ANTHROPIC] JSON delta: {event.delta.partial_json}"
                            )
                    elif event.type == "citation":
                        logger.info(f"[ANTHROPIC] Citation: {event.citation}")
                    elif event.type == "content_block_stop":
                        logger.info(
                            f"[ANTHROPIC] Content block stop at index {getattr(event, 'index', '<unknown>')}"
                        )
                    elif event.type == "message_delta":
                        logger.info(
                            f"[ANTHROPIC] Message delta stop reason: {event.delta.stop_reason}"
                        )
                    elif event.type == "message_stop":
                        logger.info(
                            f"[ANTHROPIC] Message completed after {event_count} events"
                        )

                    yield event
                    if (
                        event.type == "message_delta"
                        and event.delta.stop_reason is not None
                    ):
                        yield RawMessageStopEvent(type="message_stop")
                        break

            elif self.model_family == "amazon":
                logger.info(
                    f"[BEDROCK-AMAZON] Using Amazon model family with model: {self.model_id}"
                )

                # Prepare messages for sending to Bedrock
                if messages:
                    messages = self._adapt_messages_for_amazon_models(
                        cast(list[MessageParam], messages)
                    )
                    self._dedupe_documents(messages)
                    self._limit_documents(messages, max_documents=5)

                    logger.debug(
                        f"[BEDROCK-AMAZON] Adapted messages: {json.dumps(messages, indent=2)}"
                    )
                    tools = (
                        self._adapt_tools_for_amazon_models(tools) if tools else None
                    )
                else:
                    messages = [{"role": "user", "content": [{"text": prompt}]}]

                request_params: dict[str, Any] = {
                    "modelId": active_model,
                    "messages": messages,
                }
                if max_tokens is not None:
                    request_params["inferenceConfig"] = {"maxTokens": max_tokens}

                system_blocks: list[dict[str, Any]] | None = (
                    [{"text": system_prompt}] if system_prompt else None
                )
                # Nova takes cache points in system and messages but not tools.
                # Only the system prompt gets one: Bedrock caps a Nova cache at
                # 20K tokens and does not say what a longer cached prefix does.
                if system_blocks and bedrock_nova_supports_prompt_caching(active_model):
                    system_blocks.append({"cachePoint": {"type": "default"}})
                if system_blocks:
                    request_params["system"] = system_blocks

                if tools:
                    request_params["toolConfig"] = {"tools": tools}

                response = await asyncio.to_thread(
                    self.client.converse_stream,
                    **request_params,
                )

                logger.info(f"[BEDROCK-AMAZON] Stream created, processing chunks")
                chunk_count = 0
                stream_usage = _ConverseUsage()
                stop_reason: str | None = None
                terminal_deadline: float | None = None
                event_stream = response["stream"]
                iterator = iter(event_stream)
                while True:
                    pending_read_task = asyncio.create_task(
                        asyncio.to_thread(_next_stream_item, iterator)
                    )
                    try:
                        if terminal_deadline is None:
                            chunk = await asyncio.shield(pending_read_task)
                        else:
                            remaining = (
                                terminal_deadline - asyncio.get_running_loop().time()
                            )
                            if remaining <= 0:
                                break
                            chunk = await asyncio.wait_for(
                                asyncio.shield(pending_read_task), timeout=remaining
                            )
                    except TimeoutError:
                        if terminal_deadline is None:
                            raise
                        close_event_stream = getattr(event_stream, "close", None)
                        if close_event_stream is not None:
                            await bounded_cleanup(asyncio.to_thread(close_event_stream))
                        event_stream_closed = True
                        # Cancelling a to_thread task cannot stop its worker thread. Do not
                        # hold up response finalization for a reader that close did not unblock.
                        await bounded_task(pending_read_task)
                        pending_read_task = None
                        break
                    pending_read_task = None
                    if chunk is _STREAM_END:
                        break
                    chunk_count += 1
                    logger.debug(
                        f"[BEDROCK-AMAZON] Chunk {chunk_count}: {list(chunk.keys())}"
                    )
                    if "metadata" in chunk:
                        stream_usage = _ConverseUsage.from_response(
                            chunk["metadata"].get("usage", {})
                        )
                        if stop_reason is not None:
                            break
                        continue
                    if terminal_deadline is not None and "messageStop" not in chunk:
                        continue
                    if "messageStop" in chunk:
                        if terminal_deadline is not None:
                            continue
                        native_reason = chunk["messageStop"].get("stopReason")
                        stop_reason = (
                            "max_tokens"
                            if native_reason in ("max_tokens", "MaxTokens")
                            else (
                                "tool_use"
                                if native_reason in ("tool_use", "ToolUse")
                                else "end_turn"
                            )
                        )
                        if stop_reason == "max_tokens":
                            terminal_deadline = (
                                asyncio.get_running_loop().time()
                                + FINAL_USAGE_DRAIN_SECONDS
                            )
                        continue
                    event = self._convert_response_to_anthropic_events(chunk)
                    if event is None:
                        logger.debug(
                            f"[BEDROCK-AMAZON] Skipping unknown chunk type: {list(chunk.keys())}"
                        )
                    else:
                        yield event
                if stop_reason is not None:
                    yield RawMessageDeltaEvent(
                        type="message_delta",
                        delta=Delta(stop_reason=stop_reason),
                        usage=MessageDeltaUsage(
                            input_tokens=stream_usage.input_tokens,
                            output_tokens=stream_usage.output_tokens,
                            cache_read_input_tokens=stream_usage.cache_read_tokens,
                            cache_creation_input_tokens=stream_usage.cache_write_tokens,
                        ),
                    )
                    yield RawMessageStopEvent(type="message_stop")
                logger.info(
                    f"[BEDROCK-AMAZON] Stream completed after {chunk_count} chunks"
                )
            else:
                raise ValueError(f"Unsupported model family: {self.model_family}")

        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "Unknown")
            logger.error(
                f"[BEDROCK] AWS Bedrock client error ({error_code}): {str(e)}",
                exc_info=True,
            )
            raise self._to_provider_error(e, model=model) from e
        except Exception as e:
            logger.error(
                f"[BEDROCK] Failed to stream from AWS Bedrock: {str(e)}", exc_info=True
            )
            raise self._to_provider_error(e, model=model) from e
        finally:
            close_stream = getattr(stream, "close", None)
            if close_stream is not None:
                await bounded_cleanup(close_stream())
            close_event_stream = getattr(event_stream, "close", None)
            if close_event_stream is not None and not event_stream_closed:
                await bounded_cleanup(asyncio.to_thread(close_event_stream))
            if pending_read_task is not None:
                await bounded_task(pending_read_task)
            close_iterator = getattr(iterator, "close", None)
            if close_iterator is not None:
                await bounded_cleanup(asyncio.to_thread(close_iterator))

    async def generate_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        *,
        model: str | None = None,
        reasoning: bool = True,
    ) -> tuple[str, TokenUsage]:
        """Generate non-streaming response from AWS Bedrock Claude models."""
        try:
            active_model = model or self.model_id
            logger.info(
                f"[BEDROCK] Generating non-streaming response using model {active_model}"
            )
            if self.model_family == "anthropic":
                # Prepare the request body for Claude models
                conversation = [
                    {"role": "user", "content": [{"type": "text", "text": prompt}]}
                ]

                request_params: dict[str, Any] = {
                    "model": active_model,
                    "messages": conversation,
                    "max_tokens": max_tokens or 4096,
                }

                # Invoke the model
                message = await self.client.messages.create(**request_params)

                usage = TokenUsage(
                    input_tokens=message.usage.input_tokens,
                    output_tokens=message.usage.output_tokens,
                    cache_read_tokens=getattr(
                        message.usage, "cache_read_input_tokens", 0
                    )
                    or 0,
                    cache_creation_tokens=getattr(
                        message.usage, "cache_creation_input_tokens", 0
                    )
                    or 0,
                )

                response_text = message.content[0].text

                if not response_text:
                    raise Exception("Empty response from AWS Bedrock model")

                return response_text, usage

            elif self.model_family == "amazon":
                conversation = [{"role": "user", "content": [{"text": prompt}]}]

                converse_params: dict[str, Any] = {
                    "modelId": active_model,
                    "messages": conversation,
                }
                if max_tokens is not None:
                    converse_params["inferenceConfig"] = {"maxTokens": max_tokens}
                response = await asyncio.to_thread(
                    self.client.converse, **converse_params
                )
                logger.debug(f"generate_response: response from LLM -> {response}")

                converse_usage = _ConverseUsage.from_response(response.get("usage", {}))
                usage = TokenUsage(
                    input_tokens=converse_usage.input_tokens,
                    output_tokens=converse_usage.output_tokens,
                    cache_read_tokens=converse_usage.cache_read_tokens,
                    cache_creation_tokens=converse_usage.cache_write_tokens,
                )

                response_text = response["output"]["message"]["content"][0]["text"]
                if not response_text:
                    raise Exception("Empty response from AWS Bedrock model")

                return response_text, usage

        except ClientError as e:
            logger.error(f"AWS Bedrock client error: {str(e)}")
            raise self._to_provider_error(e, model=model) from e
        except Exception as e:
            logger.error(f"Failed to generate response from AWS Bedrock: {str(e)}")
            raise self._to_provider_error(e, model=model) from e

    async def health_check(
        self,
        *,
        model: str | None = None,
    ) -> bool:
        """Check if AWS Bedrock service is accessible."""
        try:
            active_model = model or self.model_id
            # Use the same async/synchronous client path as normal requests.
            if self.model_family == "anthropic":
                await self.client.messages.create(
                    model=active_model,
                    messages=[{"role": "user", "content": "Hello"}],
                    max_tokens=1,
                )
            elif self.model_family == "amazon":
                await asyncio.to_thread(
                    self.client.converse,
                    modelId=active_model,
                    messages=[{"role": "user", "content": [{"text": "Hello"}]}],
                    inferenceConfig={"maxTokens": 1},
                )
            else:
                return False
            return True
        except Exception:
            return False
