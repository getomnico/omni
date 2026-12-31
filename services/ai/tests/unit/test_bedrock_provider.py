from __future__ import annotations

import json

import pytest

from providers.bedrock import BedrockProvider

pytestmark = pytest.mark.unit


def _message_with_search_result_extra_fields():
    return [
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "tool-1",
                    "content": [
                        {
                            "type": "search_result",
                            "title": "Issue",
                            "source": "https://example.invalid/issue",
                            "source_type": "jira",
                            "internal_extra": "must-not-be-sent",
                            "content": [{"type": "text", "text": "body"}],
                            "citations": {"enabled": True},
                        }
                    ],
                    "is_error": False,
                }
            ],
        }
    ]


class _RecordingMessagesClient:
    def __init__(self) -> None:
        self.request_params = None

    async def create(self, **kwargs):
        self.request_params = kwargs

        async def empty_stream():
            if False:
                yield None

        return empty_stream()


class _RecordingAnthropicBedrockClient:
    def __init__(self) -> None:
        self.messages = _RecordingMessagesClient()


class _RecordingAmazonBedrockClient:
    def __init__(self) -> None:
        self.request_params = None

    def converse_stream(self, **kwargs):
        self.request_params = kwargs
        return {
            "stream": iter(
                [
                    {
                        "contentBlockDelta": {
                            "contentBlockIndex": 0,
                            "delta": {"text": "hello"},
                        }
                    }
                ]
            )
        }


@pytest.mark.asyncio
async def test_anthropic_stream_sanitizes_search_result_extras_without_mutating_source():
    provider = BedrockProvider.__new__(BedrockProvider)
    provider.model_id = "anthropic.claude-3-5-sonnet-20241022-v2:0"
    provider.model_family = "anthropic"
    provider.client = _RecordingAnthropicBedrockClient()

    messages = _message_with_search_result_extra_fields()

    events = [
        event
        async for event in provider.stream_response(prompt="ignored", messages=messages)
    ]

    assert events == []
    api_search_result = provider.client.messages.request_params["messages"][0][
        "content"
    ][0]["content"][0]
    assert api_search_result == {
        "type": "search_result",
        "title": "Issue",
        "source": "https://example.invalid/issue",
        "content": [{"type": "text", "text": "body"}],
        "citations": {"enabled": True},
    }

    internal_search_result = messages[0]["content"][0]["content"][0]
    assert internal_search_result["source_type"] == "jira"
    assert internal_search_result["internal_extra"] == "must-not-be-sent"


@pytest.mark.asyncio
async def test_amazon_stream_bridges_synchronous_bedrock_iterator():
    provider = BedrockProvider.__new__(BedrockProvider)
    provider.model_id = "amazon.nova-lite-v1:0"
    provider.model_family = "amazon"
    provider.client = _RecordingAmazonBedrockClient()

    events = [event async for event in provider.stream_response(prompt="hello")]

    assert [event.delta.text for event in events] == ["hello"]
    assert provider.client.request_params["modelId"] == "amazon.nova-lite-v1:0"


def test_amazon_message_adapter_does_not_forward_search_result_extras():
    provider = BedrockProvider.__new__(BedrockProvider)
    messages = _message_with_search_result_extra_fields()

    adapted = provider._adapt_messages_for_amazon_models(messages)

    encoded = json.dumps(adapted)
    assert "source_type" not in encoded
    assert "must-not-be-sent" not in encoded
    assert "toolResult" in encoded
    assert "document" in encoded

    internal_search_result = messages[0]["content"][0]["content"][0]
    assert internal_search_result["source_type"] == "jira"
    assert internal_search_result["internal_extra"] == "must-not-be-sent"


def test_amazon_message_adapter_preserves_top_level_document_block():
    provider = BedrockProvider.__new__(BedrockProvider)
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "document",
                    "source": {
                        "type": "text",
                        "media_type": "text/plain",
                        "data": "Document body",
                    },
                    "title": "Report.pdf",
                },
                {"type": "text", "text": "Summarize this"},
            ],
        }
    ]

    adapted = provider._adapt_messages_for_amazon_models(messages)

    adapted_blocks = adapted[0]["content"]
    assert any("Document body" in block.get("text", "") for block in adapted_blocks)


def test_amazon_message_adapter_drops_non_text_document_block():
    provider = BedrockProvider.__new__(BedrockProvider)
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": "AAAA",
                    },
                    "title": "binary.pdf",
                },
            ],
        }
    ]

    adapted = provider._adapt_messages_for_amazon_models(messages)

    adapted_blocks = adapted[0]["content"]
    assert all(block.get("type") != "document" for block in adapted_blocks)


def test_amazon_message_adapter_handles_document_with_title():
    provider = BedrockProvider.__new__(BedrockProvider)
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "document",
                    "source": {
                        "type": "text",
                        "media_type": "text/plain",
                        "data": "The content",
                    },
                    "title": "Meeting Notes",
                },
            ],
        }
    ]

    adapted = provider._adapt_messages_for_amazon_models(messages)

    adapted_blocks = adapted[0]["content"]
    assert any("Meeting Notes" in block.get("text", "") for block in adapted_blocks)
    assert any("The content" in block.get("text", "") for block in adapted_blocks)


def test_amazon_message_adapter_omits_document_in_assistant_role():
    provider = BedrockProvider.__new__(BedrockProvider)
    messages = [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "document",
                    "source": {
                        "type": "text",
                        "media_type": "text/plain",
                        "data": "Assistant body",
                    },
                    "title": "Doc.pdf",
                },
            ],
        }
    ]

    adapted = provider._adapt_messages_for_amazon_models(messages)

    adapted_blocks = adapted[0]["content"]
    assert all(
        "Assistant body" not in block.get("text", "") for block in adapted_blocks
    )


_WEATHER_TOOL = {
    "name": "get_weather",
    "description": "Get the weather.",
    "input_schema": {"type": "object", "properties": {}},
}


def _claude_provider(model_id: str) -> BedrockProvider:
    provider = BedrockProvider.__new__(BedrockProvider)
    provider.model_id = model_id
    provider.model_family = "anthropic"
    provider.client = _RecordingAnthropicBedrockClient()
    return provider


def _two_turn_messages() -> list[dict]:
    return [
        {"role": "user", "content": [{"type": "text", "text": "first"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "answer"}]},
        {"role": "user", "content": [{"type": "text", "text": "second"}]},
    ]


@pytest.mark.parametrize(
    "model_id",
    [
        "anthropic.claude-sonnet-4-6",
        "anthropic.claude-sonnet-4-20250514-v1:0",
        "au.anthropic.claude-sonnet-4-5-20250929-v1:0",
        "us.anthropic.claude-opus-4-1-20250805-v1:0",
        "us.anthropic.claude-opus-4-5-20251101-v1:0",
        "global.anthropic.claude-haiku-4-5-20251001-v1:0",
        "anthropic.claude-opus-4-6-v1",
        "anthropic.claude-sonnet-5",
        "eu.anthropic.claude-sonnet-5-5",
        "anthropic.claude-fable-5-2",
    ],
)
@pytest.mark.asyncio
async def test_claude_stream_sets_cache_points_on_supported_models(model_id):
    provider = _claude_provider(model_id)
    messages = _two_turn_messages()
    tools = [dict(_WEATHER_TOOL), {**_WEATHER_TOOL, "name": "get_time"}]

    _ = [
        e
        async for e in provider.stream_response(
            prompt="",
            messages=messages,
            tools=tools,
            system_prompt="You are helpful.",
        )
    ]

    params = provider.client.messages.request_params
    assert params["system"] == [
        {
            "type": "text",
            "text": "You are helpful.",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    assert "cache_control" not in params["tools"][0]
    assert params["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    sent_messages = params["messages"]
    assert sent_messages[-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert all(
        "cache_control" not in block
        for message in sent_messages[:-1]
        for block in message["content"]
    )
    # The stored history and the shared tool definitions stay untouched.
    assert "cache_control" not in messages[-1]["content"][-1]
    assert all("cache_control" not in tool for tool in tools)


@pytest.mark.parametrize(
    "model_id",
    [
        "anthropic.claude-3-5-sonnet-20241022-v2:0",
        "anthropic.claude-3-7-sonnet-20250219-v1:0",
        "anthropic.claude-opus-4-20250514-v1:0",
        "anthropic.claude-3-5-haiku-20241022-v1:0",
        "arn:aws:bedrock:us-east-1:123456789012:application-inference-profile/abc123",
    ],
)
@pytest.mark.asyncio
async def test_claude_stream_sets_no_cache_points_on_unsupported_models(model_id):
    provider = _claude_provider(model_id)

    _ = [
        e
        async for e in provider.stream_response(
            prompt="",
            messages=_two_turn_messages(),
            tools=[dict(_WEATHER_TOOL)],
            system_prompt="You are helpful.",
        )
    ]

    params = provider.client.messages.request_params
    assert params["system"] == "You are helpful."
    assert "cache_control" not in json.dumps(params)


@pytest.mark.asyncio
async def test_claude_stream_drops_stale_cache_control_from_history():
    provider = _claude_provider("anthropic.claude-sonnet-4-6")
    messages = _two_turn_messages()
    messages[0]["content"][0]["cache_control"] = {"type": "ephemeral"}

    _ = [e async for e in provider.stream_response(prompt="", messages=messages)]

    sent = provider.client.messages.request_params["messages"]
    assert "cache_control" not in sent[0]["content"][0]
    assert json.dumps(sent).count("cache_control") == 1


@pytest.mark.asyncio
async def test_claude_stream_skips_thinking_block_for_message_cache_point():
    provider = _claude_provider("anthropic.claude-sonnet-4-6")
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "partial"},
                {"type": "thinking", "thinking": "hmm", "signature": "sig"},
            ],
        },
    ]

    _ = [e async for e in provider.stream_response(prompt="", messages=messages)]

    last = provider.client.messages.request_params["messages"][-1]["content"]
    assert last[0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in last[1]


@pytest.mark.parametrize(
    ("model_id", "expects_cache_point"),
    [
        ("amazon.nova-lite-v1:0", True),
        ("us.amazon.nova-pro-v1:0", True),
        ("amazon.nova-micro-v1:0", True),
        ("global.amazon.nova-2-lite-v1:0", True),
        ("amazon.nova-premier-v1:0", False),
    ],
)
@pytest.mark.asyncio
async def test_nova_stream_caches_system_prompt_on_supported_models(
    model_id, expects_cache_point
):
    provider = BedrockProvider.__new__(BedrockProvider)
    provider.model_id = model_id
    provider.model_family = "amazon"
    provider.client = _RecordingAmazonBedrockClient()

    _ = [
        e
        async for e in provider.stream_response(
            prompt="",
            messages=_two_turn_messages(),
            tools=[dict(_WEATHER_TOOL)],
            system_prompt="You are helpful.",
        )
    ]

    params = provider.client.request_params
    expected_system = [{"text": "You are helpful."}]
    if expects_cache_point:
        expected_system.append({"cachePoint": {"type": "default"}})
    assert params["system"] == expected_system
    assert "cachePoint" not in json.dumps(params["messages"])
    assert "cachePoint" not in json.dumps(params["toolConfig"])


class _NovaUsageClient:
    def converse_stream(self, **kwargs):
        return {
            "stream": iter(
                [
                    {"messageStart": {"role": "assistant"}},
                    {"messageStop": {"stopReason": "end_turn"}},
                    {
                        "metadata": {
                            "usage": {
                                "inputTokens": 12,
                                "outputTokens": 3,
                                "cacheReadInputTokens": 1500,
                                "cacheWriteInputTokens": 0,
                            }
                        }
                    },
                ]
            )
        }


@pytest.mark.asyncio
async def test_nova_stream_reports_cache_tokens():
    provider = BedrockProvider.__new__(BedrockProvider)
    provider.model_id = "amazon.nova-lite-v1:0"
    provider.model_family = "amazon"
    provider.client = _NovaUsageClient()

    events = [e async for e in provider.stream_response(prompt="hello")]

    delta = next(e for e in events if e.type == "message_delta")
    assert delta.usage.input_tokens == 12
    assert delta.usage.cache_read_input_tokens == 1500
    assert delta.usage.cache_creation_input_tokens == 0


def test_limit_documents_keeps_tool_results_whose_documents_were_all_removed():
    provider = BedrockProvider.__new__(BedrockProvider)
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "tool-old",
                        "content": [{"document": {"name": "old"}}],
                    }
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "tool-new",
                        "content": [{"document": {"name": "new"}}],
                    }
                }
            ],
        },
    ]

    provider._limit_documents(messages, max_documents=1)

    assert messages[0]["content"] == [
        {
            "toolResult": {
                "toolUseId": "tool-old",
                "content": [{"text": "<Documents removed to meet API limits>"}],
            }
        }
    ]
    assert messages[1]["content"][0]["toolResult"]["content"] == [
        {"document": {"name": "new"}}
    ]
