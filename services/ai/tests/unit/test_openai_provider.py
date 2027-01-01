from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseUsage
from openai.types.responses.response_usage import (
    InputTokensDetails,
    OutputTokensDetails,
)

from db.usage_events import UsageEventsRepository
from providers import ProviderError
from providers.azure_foundry import AzureFoundryProvider
from providers.openai import OpenAIProvider, _convert_tools_to_openai
from services.usage import UsageContext, UsagePurpose, UsageTracker
from tools.widget_handler import RENDER_WIDGET_TOOL

pytestmark = pytest.mark.unit


def test_convert_messages_does_not_forward_search_result_extras():
    provider = OpenAIProvider.__new__(OpenAIProvider)
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call-1",
                    "content": [
                        {
                            "type": "search_result",
                            "title": "Issue",
                            "source": "https://example.invalid/issue",
                            "source_type": "jira",
                            "internal_extra": "must-not-be-sent",
                            "content": [{"type": "text", "text": "body"}],
                        }
                    ],
                }
            ],
        }
    ]

    converted = provider._convert_messages(messages)

    encoded = json.dumps(converted)
    assert "source_type" not in encoded
    assert "must-not-be-sent" not in encoded
    assert converted == [
        {
            "type": "function_call_output",
            "call_id": "call-1",
            "output": "[Issue](https://example.invalid/issue)\nbody",
        }
    ]

    internal_search_result = messages[0]["content"][0]["content"][0]
    assert internal_search_result["source_type"] == "jira"
    assert internal_search_result["internal_extra"] == "must-not-be-sent"


class _FakeStream:
    def __aiter__(self):
        return self._events()

    async def _events(self):
        yield SimpleNamespace(
            type="response.completed", response=SimpleNamespace(usage=None)
        )


class _FakeResponses:
    def __init__(self, response=None):
        self.params = None
        self.response = response or SimpleNamespace(
            status="completed", usage=None, output_text="ok"
        )

    async def create(self, **params):
        self.params = params
        return self.response


def _provider_with_fake_client(model: str, response=None):
    responses = _FakeResponses(response=response)
    provider = OpenAIProvider.__new__(OpenAIProvider)
    provider.model = model
    provider.client = SimpleNamespace(responses=responses)
    return provider, responses


@pytest.mark.parametrize(
    "model",
    ["gpt-5", "gpt-5.2", "gpt-5.4", "gpt-5.4-mini", "gpt-5.5"],
)
@pytest.mark.asyncio
async def test_generate_response_raises_output_limit_floor_for_gpt5(model):
    provider, responses = _provider_with_fake_client(model)

    await provider.generate_response("title", max_tokens=20)

    assert responses.params["model"] == model
    assert responses.params["max_output_tokens"] == 1024
    assert "temperature" not in responses.params
    assert "top_p" not in responses.params


@pytest.mark.parametrize(
    ("model", "effort", "max_output_tokens"),
    [
        ("gpt-5.6-luna", "none", 20),
        ("gpt-5-mini", "minimal", 1024),
        ("o4-mini", "low", 1024),
    ],
)
@pytest.mark.asyncio
async def test_generate_response_without_reasoning_sends_lowest_effort(
    model, effort, max_output_tokens
):
    provider, responses = _provider_with_fake_client(model)

    await provider.generate_response("classify", max_tokens=20, reasoning=False)

    assert responses.params["reasoning"] == {"effort": effort}
    assert responses.params["max_output_tokens"] == max_output_tokens


@pytest.mark.asyncio
async def test_generate_response_without_reasoning_leaves_other_models_alone():
    provider, responses = _provider_with_fake_client("gpt-4.1")

    await provider.generate_response("classify", max_tokens=20, reasoning=False)

    assert "reasoning" not in responses.params
    assert responses.params["max_output_tokens"] == 20


@pytest.mark.asyncio
async def test_generate_response_reports_the_limit_it_sent_when_incomplete():
    provider, _ = _provider_with_fake_client(
        "gpt-5.6-luna",
        response=SimpleNamespace(status="incomplete", usage=None, output_text=""),
    )
    provider.model_name = "gpt-5.6-luna"

    with pytest.raises(ProviderError, match="max_output_tokens=20 exhausted"):
        await provider.generate_response("classify", max_tokens=20, reasoning=False)


@pytest.mark.asyncio
async def test_stream_response_raises_output_limit_floor_for_gpt5():
    provider, responses = _provider_with_fake_client("gpt-5.2", response=_FakeStream())

    events = [event async for event in provider.stream_response("hello", max_tokens=20)]

    assert responses.params["max_output_tokens"] == 1024
    assert "temperature" not in responses.params
    assert "top_p" not in responses.params
    assert events[-1].type == "message_stop"


@pytest.mark.asyncio
async def test_stream_response_sends_system_prompt_as_first_input_item():
    provider, responses = _provider_with_fake_client("gpt-5.2", response=_FakeStream())

    _ = [
        event
        async for event in provider.stream_response(
            "", messages=[{"role": "user", "content": "hi"}], system_prompt="Be brief."
        )
    ]

    assert "instructions" not in responses.params
    assert responses.params["input"][0] == {"role": "developer", "content": "Be brief."}
    assert responses.params["input"][1] == {"role": "user", "content": "hi"}
    assert responses.params["prompt_cache_key"].startswith("omni-")


@pytest.mark.asyncio
async def test_stream_response_cache_key_follows_system_prompt():
    keys = []
    for system_prompt in ("Be brief.", "Be brief.", "Be thorough."):
        provider, responses = _provider_with_fake_client(
            "gpt-5.2", response=_FakeStream()
        )
        _ = [
            e async for e in provider.stream_response("hi", system_prompt=system_prompt)
        ]
        keys.append(responses.params["prompt_cache_key"])

    assert keys[0] == keys[1]
    assert keys[0] != keys[2]


@pytest.mark.asyncio
async def test_health_check_uses_reasoning_model_token_floor():
    provider, responses = _provider_with_fake_client("gpt-5.2")

    assert await provider.health_check() is True
    assert responses.params["max_output_tokens"] == 1024


def test_convert_messages_handles_only_user_text_documents():
    provider = OpenAIProvider.__new__(OpenAIProvider)
    text_document = {
        "type": "document",
        "title": "Report.pdf",
        "source": {"type": "text", "data": "Q3 revenue grew 14%."},
    }
    binary_document = {
        "type": "document",
        "source": {"type": "base64", "data": "ignored"},
    }

    converted = provider._convert_messages(
        [
            {"role": "user", "content": [text_document, binary_document]},
            {"role": "assistant", "content": [text_document]},
        ]
    )

    assert converted == [
        {
            "role": "user",
            "content": (
                'Document title: "Report.pdf"\n'
                "Document content:\nQ3 revenue grew 14%."
            ),
        }
    ]


@pytest.mark.asyncio
async def test_stream_response_omits_max_output_tokens_when_not_given():
    provider, responses = _provider_with_fake_client("gpt-5.2", response=_FakeStream())

    [event async for event in provider.stream_response("hello")]

    assert "max_output_tokens" not in responses.params


def _usage(input_tokens: int, cached_tokens: int) -> ResponseUsage:
    return ResponseUsage(
        input_tokens=input_tokens,
        input_tokens_details=InputTokensDetails(cached_tokens=cached_tokens),
        output_tokens=12,
        output_tokens_details=OutputTokensDetails(reasoning_tokens=0),
        total_tokens=input_tokens + 12,
    )


class _UsageStream:
    def __init__(self, event_type: str, usage: ResponseUsage):
        self.event_type = event_type
        self.usage = usage

    def __aiter__(self):
        return self._events()

    async def _events(self):
        yield SimpleNamespace(
            type=self.event_type,
            response=SimpleNamespace(usage=self.usage, incomplete_details=None),
        )


async def _tracked_usage(provider) -> tuple[int, int]:
    tracker = UsageTracker(
        UsageContext(
            user_id=None,
            model_id="model-1",
            model_name="gpt-5.2",
            provider_type="openai",
            purpose=UsagePurpose.CHAT,
        ),
        events_repo=UsageEventsRepository(),
    )
    _ = [e async for e in tracker.wrap_stream(provider.stream_response("hi"))]
    return tracker.input_tokens, tracker.cache_read_tokens


@pytest.mark.parametrize("event_type", ["response.completed", "response.incomplete"])
@pytest.mark.asyncio
async def test_stream_usage_counts_cached_tokens_once(event_type):
    provider, _ = _provider_with_fake_client(
        "gpt-5.2", response=_UsageStream(event_type, _usage(8000, 7936))
    )

    assert await _tracked_usage(provider) == (64, 7936)


@pytest.mark.asyncio
async def test_generate_response_usage_counts_cached_tokens_once():
    provider, _ = _provider_with_fake_client(
        "gpt-5.2",
        response=SimpleNamespace(
            status="completed", usage=_usage(8000, 7936), output_text="ok"
        ),
    )

    _, usage = await provider.generate_response("hi")

    assert (usage.input_tokens, usage.cache_read_tokens) == (64, 7936)


@pytest.mark.asyncio
async def test_azure_foundry_gpt_usage_counts_cached_tokens_once():
    provider = AzureFoundryProvider(
        "https://example-resource.services.ai.azure.com", "gpt-5.2", api_key="k"
    )
    assert isinstance(provider._delegate, OpenAIProvider)
    provider._delegate.client = SimpleNamespace(
        responses=_FakeResponses(
            response=_UsageStream("response.completed", _usage(8000, 7936))
        )
    )

    assert await _tracked_usage(provider) == (64, 7936)


def test_convert_tools_turns_strict_mode_off_only_for_open_schemas():
    closed = {
        "name": "search",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "additionalProperties": False,
        },
    }

    search, widget = _convert_tools_to_openai([closed, RENDER_WIDGET_TOOL])

    assert "strict" not in search
    assert widget["strict"] is False
