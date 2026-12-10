"""Prompt cache breakpoints for Anthropic Messages API requests on Bedrock.

Model support follows the model table in the AWS Bedrock prompt caching guide
and the Bedrock model cards. The table leaves out Sonnet 4, Sonnet 4.5 and Opus
4.1, but their model cards list explicit caching with a 1,024-token minimum. A
model neither source lists gets no cache points, because Bedrock does not
document what it does with a cache point on a model that cannot cache.
"""

import re
from dataclasses import dataclass
from typing import Any, cast

from anthropic.types import (
    CacheControlEphemeralParam,
    ContentBlockParam,
    MessageParam,
    TextBlockParam,
    ToolParam,
)


def _ephemeral() -> CacheControlEphemeralParam:
    return {"type": "ephemeral"}


_UNCACHEABLE_BLOCK_TYPES = frozenset({"thinking", "redacted_thinking"})

# Earliest version of each Claude family that Bedrock lists for prompt caching.
# Families missing here (Fable, Mythos) support it from their first release.
# Opus 4.0 has no model card that lists caching, so Opus starts at 4.1.
_BEDROCK_CLAUDE_MIN_CACHING_VERSION: dict[str, tuple[int, int]] = {
    "opus": (4, 1),
    "sonnet": (4, 0),
    "haiku": (4, 5),
}
_BEDROCK_CLAUDE_CACHING_FAMILIES = frozenset(
    {"opus", "sonnet", "haiku", "fable", "mythos"}
)
# Matches "claude-opus-4-5-20251101-v1:0", "claude-sonnet-5", "claude-opus-4-6-v1".
# The optional minor version is one or two digits, so a date suffix is not read
# as one. Older "claude-3-5-sonnet" style IDs never match.
_BEDROCK_CLAUDE_MODEL_RE = re.compile(
    r"claude-(?P<family>[a-z]+)-(?P<major>\d+)(?:-(?P<minor>\d{1,2}))?(?![0-9])"
)
_BEDROCK_NOVA_CACHING_MODEL_RE = re.compile(r"amazon\.nova-(?:2-lite|pro|lite|micro)-v")


def bedrock_claude_supports_prompt_caching(model_id: str) -> bool:
    """Whether Bedrock accepts cache_control for this Claude model or inference profile ID."""
    match = _BEDROCK_CLAUDE_MODEL_RE.search(model_id.lower())
    if match is None:
        return False
    family = match["family"]
    if family not in _BEDROCK_CLAUDE_CACHING_FAMILIES:
        return False
    version = (int(match["major"]), int(match["minor"] or 0))
    return version >= _BEDROCK_CLAUDE_MIN_CACHING_VERSION.get(family, (0, 0))


def bedrock_nova_supports_prompt_caching(model_id: str) -> bool:
    """Whether Bedrock Converse accepts cachePoint blocks for this Nova model ID."""
    return _BEDROCK_NOVA_CACHING_MODEL_RE.search(model_id.lower()) is not None


@dataclass(frozen=True)
class CachedAnthropicRequest:
    messages: list[MessageParam]
    tools: list[ToolParam] | None
    system: list[TextBlockParam] | None


def _without_cache_control(block: ContentBlockParam) -> ContentBlockParam:
    copied = cast(dict[str, Any], dict(block))
    copied.pop("cache_control", None)
    return cast(ContentBlockParam, copied)


def _is_cacheable(block: ContentBlockParam) -> bool:
    if block["type"] in _UNCACHEABLE_BLOCK_TYPES:
        return False
    if block["type"] == "text":
        return bool(cast(TextBlockParam, block)["text"])
    return True


def with_anthropic_cache_breakpoints(
    messages: list[MessageParam],
    tools: list[ToolParam] | None,
    system_prompt: str | None,
) -> CachedAnthropicRequest:
    """Copy a Messages API request with breakpoints on the last tool, the system
    prompt and the last message.

    The inputs are left untouched: message blocks are shared with the stored
    chat history and tool definitions with the tool handlers. Any cache_control
    already on a block is dropped so the request stays within the four
    breakpoints the API allows.
    """
    cached_messages: list[MessageParam] = []
    for message in messages:
        content = message["content"]
        blocks: list[ContentBlockParam] = (
            [{"type": "text", "text": content}]
            if isinstance(content, str)
            else [_without_cache_control(cast(ContentBlockParam, b)) for b in content]
        )
        cached_messages.append({"role": message["role"], "content": blocks})

    if cached_messages:
        last_blocks = cast(list[ContentBlockParam], cached_messages[-1]["content"])
        for block in reversed(last_blocks):
            if _is_cacheable(block):
                cast(dict[str, Any], block)["cache_control"] = _ephemeral()
                break

    cached_tools: list[ToolParam] | None = None
    if tools:
        cached_tools = [
            cast(ToolParam, {k: v for k, v in tool.items() if k != "cache_control"})
            for tool in tools
        ]
        cached_tools[-1]["cache_control"] = _ephemeral()

    system: list[TextBlockParam] | None = (
        [{"type": "text", "text": system_prompt, "cache_control": _ephemeral()}]
        if system_prompt
        else None
    )
    return CachedAnthropicRequest(
        messages=cached_messages, tools=cached_tools, system=system
    )
