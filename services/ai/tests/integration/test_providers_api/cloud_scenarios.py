"""Provider-agnostic live scenarios shared by the Bedrock, Vertex AI and Azure
Foundry tests.

Each scenario drives ``provider.stream_response`` / ``generate_response`` the
way the chat pipeline does and asserts on the Anthropic-shaped event stream
every provider emits.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field

from anthropic.types import MessageParam
from anthropic.types.message_stream_event import MessageStreamEvent

from providers import LLMProvider
from tests.integration.test_providers_api.conftest import report_usage, stream_usage

WEATHER_TOOL = {
    "name": "get_weather",
    "description": "Get the current weather for a city.",
    "input_schema": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
}

_LONG_PROMPT = (
    "Write a detailed, numbered list of 40 different uses for a paperclip, "
    "one full sentence each."
)
_SMALL_CAP = 40


@dataclass
class StreamResult:
    events: list[MessageStreamEvent]
    text: str
    stop_reason: str | None
    tool_blocks: list[dict] = field(default_factory=list)

    @property
    def output_tokens(self) -> int | None:
        usage = stream_usage(self.events)
        return usage[1] if usage else None


async def collect(
    provider: LLMProvider,
    *,
    prompt: str = "",
    messages: list[MessageParam] | None = None,
    tools: list[dict] | None = None,
    max_tokens: int | None,
    system_prompt: str | None = None,
) -> StreamResult:
    events = [
        e
        async for e in provider.stream_response(
            prompt=prompt,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            system_prompt=system_prompt,
        )
    ]
    assert events, "stream produced no events"
    assert events[-1].type == "message_stop"

    text = ""
    stop_reason: str | None = None
    tool_blocks: list[dict] = []
    for event in events:
        if (
            event.type == "content_block_start"
            and event.content_block.type == "tool_use"
        ):
            block = event.content_block
            rebuilt = {
                "type": "tool_use",
                "id": block.id,
                "name": block.name,
                "input": "",
            }
            # Gemini 3 rejects the follow-up request unless the opaque
            # thought signature travels back on the tool_use block.
            signature = getattr(block, "_gemini_thought_signature", None)
            if signature is not None:
                rebuilt["_gemini_thought_signature"] = signature
            tool_blocks.append(rebuilt)
        elif event.type == "content_block_delta":
            if event.delta.type == "text_delta":
                text += event.delta.text
            elif event.delta.type == "input_json_delta":
                tool_blocks[-1]["input"] += event.delta.partial_json
        elif event.type == "message_delta" and event.delta.stop_reason:
            stop_reason = event.delta.stop_reason
    for block in tool_blocks:
        block["input"] = json.loads(block["input"] or "{}")
    return StreamResult(events, text, stop_reason, tool_blocks)


async def check_generate(
    provider: LLMProvider, tag: str, max_tokens: int | None
) -> None:
    text, usage = await provider.generate_response(
        "Reply with exactly one word: pong", max_tokens=max_tokens
    )
    assert text.strip(), "generate_response returned no text"
    assert usage.input_tokens > 0
    assert usage.output_tokens > 0
    report_usage(f"{tag}.generate", usage.input_tokens, usage.output_tokens)


async def check_stream(provider: LLMProvider, tag: str, max_tokens: int | None) -> None:
    result = await collect(
        provider, prompt="Count from one to three.", max_tokens=max_tokens
    )
    assert result.text.strip(), "stream produced no text"
    assert result.stop_reason == "end_turn"
    usage = stream_usage(result.events)
    assert usage is not None, f"{tag} stream carried no usage on message_delta"
    report_usage(f"{tag}.stream", usage[0], usage[1])


async def check_tool_round_trip(
    provider: LLMProvider, tag: str, max_tokens: int | None
) -> None:
    messages: list[MessageParam] = [
        {
            "role": "user",
            "content": "What is the weather in Bangalore? Use the get_weather tool.",
        }
    ]
    first = await collect(
        provider, messages=messages, tools=[WEATHER_TOOL], max_tokens=max_tokens
    )
    assert first.tool_blocks, "model did not call get_weather"
    call = first.tool_blocks[0]
    assert call["name"] == "get_weather"
    assert re.fullmatch(r"[a-zA-Z0-9_-]+", call["id"]), f"bad tool id {call['id']!r}"
    assert isinstance(call["input"], dict) and "city" in call["input"]

    assistant_blocks: list[dict] = []
    if first.text.strip():
        assistant_blocks.append({"type": "text", "text": first.text})
    assistant_blocks.append(call)
    continuation: list[MessageParam] = [
        messages[0],
        {"role": "assistant", "content": assistant_blocks},
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": call["id"],
                    "content": "The weather in Bangalore is sunny and 28C.",
                }
            ],
        },
    ]
    second = await collect(
        provider, messages=continuation, tools=[WEATHER_TOOL], max_tokens=max_tokens
    )
    assert second.text.strip(), "no final answer after the tool result"
    usage = stream_usage(first.events) or stream_usage(second.events)
    assert usage is not None, f"{tag} stream carried no usage on message_delta"
    report_usage(f"{tag}.tool", usage[0], usage[1])


async def check_small_cap_truncates(
    provider: LLMProvider, tag: str, *, reports_max_tokens_stop: bool
) -> None:
    """A small explicit cap must cut a long answer short.

    Claude streams surface the cap as ``stop_reason == "max_tokens"``. Other
    families may report ``end_turn``, so for them only the token count is
    asserted.
    """
    result = await collect(provider, prompt=_LONG_PROMPT, max_tokens=_SMALL_CAP)
    if reports_max_tokens_stop:
        assert result.stop_reason == "max_tokens"
    output_tokens = result.output_tokens
    assert output_tokens is not None
    assert (
        output_tokens <= _SMALL_CAP + 20
    ), f"{tag}: output_tokens={output_tokens} ignores max_tokens={_SMALL_CAP}"
    report_usage(f"{tag}.small_cap", *(stream_usage(result.events) or (0, 0)))


async def check_uncapped_completes(provider: LLMProvider, tag: str) -> None:
    """Omitting ``max_tokens`` must still produce a complete response.

    Claude providers fall back to a default cap; non-Claude providers send no
    limit. Either way the answer must finish normally.
    """
    result = await collect(
        provider, prompt="Name three primary colors.", max_tokens=None
    )
    assert result.text.strip()
    assert result.stop_reason == "end_turn"


# Long enough to clear every provider's minimum cacheable prefix (4,096 tokens
# for the strictest Claude models, 1,024 for OpenAI and Nova).
CACHEABLE_SYSTEM_PROMPT = "You are a terse assistant. Follow these reference rules.\n" + "\n".join(
    f"Rule {i}: if the user mentions project {i}, reply with code word W{(i * 7919) % 10007}."
    for i in range(400)
)
_CACHE_HIT_ATTEMPTS = 3


def cache_read_tokens(events: list[MessageStreamEvent]) -> int:
    """Largest cache read count on the stream's message_start or message_delta."""
    reads = [0]
    for event in events:
        usage = None
        if event.type == "message_start":
            usage = event.message.usage
        elif event.type == "message_delta":
            usage = event.usage
        if usage is not None and usage.cache_read_input_tokens:
            reads.append(usage.cache_read_input_tokens)
    return max(reads)


async def check_prompt_cache_across_turns(
    provider: LLMProvider,
    tag: str,
    *,
    max_tokens: int | None,
    tools: list[dict] | None = None,
) -> int:
    """The second turn of a chat must read the prefix the first turn cached.

    Hits are best effort (a request can land on a server without the entry),
    so the second turn is retried a few times. Returns the tokens read.
    """
    tools = tools if tools is not None else [WEATHER_TOOL]
    first_turn: list[MessageParam] = [
        {"role": "user", "content": "Reply with one word: hello."}
    ]
    first = await collect(
        provider,
        messages=first_turn,
        tools=tools,
        max_tokens=max_tokens,
        system_prompt=CACHEABLE_SYSTEM_PROMPT,
    )
    assert first.text.strip(), f"{tag}: first turn produced no text"
    second_turn: list[MessageParam] = [
        *first_turn,
        {"role": "assistant", "content": [{"type": "text", "text": first.text}]},
        {"role": "user", "content": "Now reply with one word: goodbye."},
    ]

    async def second_turn_cache_read() -> tuple[StreamResult, int]:
        result = await collect(
            provider,
            messages=second_turn,
            tools=tools,
            max_tokens=max_tokens,
            system_prompt=CACHEABLE_SYSTEM_PROMPT,
        )
        return result, cache_read_tokens(result.events)

    second, read = await second_turn_cache_read()
    for _ in range(_CACHE_HIT_ATTEMPTS - 1):
        if read > 0:
            break
        await asyncio.sleep(2)
        second, read = await second_turn_cache_read()
    assert read > 0, f"{tag}: second turn read no cached tokens"
    report_usage(f"{tag}.cache", *(stream_usage(second.events) or (0, 0)))
    return read
