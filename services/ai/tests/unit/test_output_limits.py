from collections.abc import AsyncIterator
from typing import Any, ClassVar

import pytest
from anthropic import MessageStreamEvent
from anthropic.types import Message, RawMessageStartEvent, RawMessageStopEvent, Usage

from providers import LLMProvider, TokenUsage
from providers.output_limits import (
    _learned_limits,
    context_room_from_error,
    known_output_limit,
    output_limit_from_error,
    resolve_max_output_tokens,
    smaller_max_tokens_from_error,
)
from providers.types import ProviderError, ProviderType
from services.compaction import ConversationCompactor
from streaming.generate import event_stream_with_context_retry


@pytest.fixture(autouse=True)
def _clear_learned_limits():
    _learned_limits.clear()
    yield
    _learned_limits.clear()


@pytest.mark.parametrize(
    ("model", "limit"),
    [
        ("gpt-4o-2024-08-06", 16_384),
        ("gpt-4o-mini", 16_384),
        ("gpt-4.1", 32_768),
        ("gpt-4-0613", 8_192),
        ("gpt-4-turbo-2024-04-09", 4_096),
        ("gpt-3.5-turbo-16k", 4_096),
        ("anthropic.claude-3-5-sonnet-20241022-v2:0", 8_192),
        ("claude-3-haiku-20240307", 4_096),
        ("gpt-5.6-sol", None),
        ("claude-sonnet-5", None),
        ("claude-3-7-sonnet-20250219", None),
        ("gemini-3.5-flash", None),
    ],
)
def test_known_output_limit(model: str, limit: int | None):
    assert known_output_limit(model) == limit


@pytest.mark.parametrize(
    ("message", "limit"),
    [
        (
            "Error code: 400 - max_tokens is too large: 32768. This model supports "
            "at most 16384 completion tokens, whereas you provided 32768.",
            16_384,
        ),
        (
            "Error code: 400 - max_tokens: 32768 > 8192, which is the maximum "
            "allowed number of output tokens for claude-3-5-sonnet-20241022",
            8_192,
        ),
        (
            "ValidationException: The maximum tokens you requested exceeds the "
            "model limit of 4096",
            4_096,
        ),
        (
            "Error code: 400 - Invalid max_tokens value, the valid range of "
            "max_tokens is [1, 8192]",
            8_192,
        ),
        (
            "400 INVALID_ARGUMENT. Unable to submit request because it has a "
            "maxOutputTokens value of 100000 but the supported range is from 1 "
            "(inclusive) to 65537 (exclusive).",
            65_536,
        ),
        ("Error code: 401 - invalid x-api-key", None),
    ],
)
def test_output_limit_from_error(message: str, limit: int | None):
    assert output_limit_from_error(message) == limit


def test_context_room_from_error():
    message = (
        "input length and `max_tokens` exceed context limit: 188240 + 32768 > "
        "200000, decrease input length or `max_tokens` and try again"
    )
    assert context_room_from_error(message) == 11_760


def test_resolve_uses_default_when_model_limit_is_unknown(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    assert resolve_max_output_tokens(None) == 32_768


def test_resolve_clamps_to_model_limit(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    assert resolve_max_output_tokens(16_384) == 16_384


def test_resolve_shrinks_to_room_left_in_context(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    assert (
        resolve_max_output_tokens(
            None,
            context_window_tokens=128_000,
            estimated_input_tokens=100_000,
            min_output_tokens=8_192,
            safety_margin_ratio=0.1,
        )
        == 15_200
    )


def test_resolve_keeps_compaction_reserve_when_context_is_full(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    assert (
        resolve_max_output_tokens(
            4_096,
            context_window_tokens=128_000,
            estimated_input_tokens=127_000,
            min_output_tokens=8_192,
            safety_margin_ratio=0.1,
        )
        == 4_096
    )
    assert (
        resolve_max_output_tokens(
            None,
            context_window_tokens=128_000,
            estimated_input_tokens=127_000,
            min_output_tokens=8_192,
            safety_margin_ratio=0.1,
        )
        == 8_192
    )


def test_resolve_respects_configured_default(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 2_000)
    assert resolve_max_output_tokens(16_384) == 2_000


def _openai_limit_error(model: str) -> ProviderError:
    return ProviderError(
        "max_tokens is too large: 32768. This model supports at most 16384 "
        "completion tokens, whereas you provided 32768.",
        provider_type=ProviderType.OPENAI,
        model=model,
        status_code=400,
    )


async def test_learned_limit_is_used_for_later_requests():
    error = _openai_limit_error("gpt-x")
    assert smaller_max_tokens_from_error(error, "gpt-x", 32_768) == 16_384
    assert await _ScriptedProvider([]).get_max_output_tokens("gpt-x") == 16_384


def test_limit_not_smaller_than_request_is_ignored():
    error = _openai_limit_error("gpt-x")
    assert smaller_max_tokens_from_error(error, "gpt-x", 4_096) is None


class _ScriptedProvider(LLMProvider):
    provider_type: ClassVar[ProviderType] = ProviderType.OPENAI

    def __init__(self, failures: list[ProviderError]):
        self.model_name = "gpt-4o"
        self.failures = failures
        self.requested_max_tokens: list[int | None] = []

    async def stream_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        messages: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
        *,
        model: str | None = None,
    ) -> AsyncIterator[MessageStreamEvent]:
        self.requested_max_tokens.append(max_tokens)
        if self.failures:
            raise self.failures.pop(0)
        yield RawMessageStartEvent(
            type="message_start",
            message=Message(
                id="msg",
                type="message",
                role="assistant",
                model=model or "gpt-4o",
                content=[],
                stop_reason=None,
                stop_sequence=None,
                usage=Usage(input_tokens=0, output_tokens=0),
            ),
        )
        yield RawMessageStopEvent(type="message_stop")

    async def generate_response(
        self, prompt: str, max_tokens: int | None = None, *, model: str | None = None
    ) -> tuple[str, TokenUsage]:
        raise NotImplementedError

    async def health_check(self) -> bool:
        return True


async def _collect(provider: _ScriptedProvider) -> list[object]:
    events = []
    async for event in event_stream_with_context_retry(
        turn_tools=[],
        conversation_messages=[{"role": "user", "content": "hi"}],
        llm_provider=provider,
        chat_user_id="user",
        chat_id="chat",
        system_prompt="system",
        compactor=ConversationCompactor(provider),
        latest_compaction_summary=None,
        summarizer_context_window_tokens=128_000,
        model_context_window_tokens=128_000,
    ):
        events.append(event)
    return events


async def test_chat_request_starts_at_model_limit(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    provider = _ScriptedProvider([])
    events = await _collect(provider)
    assert provider.requested_max_tokens == [16_384]
    assert len(events) == 2


async def test_chat_request_retries_with_limit_from_error(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    provider = _ScriptedProvider([_openai_limit_error("gpt-new")])
    provider.model_name = "gpt-new"
    events = await _collect(provider)
    assert provider.requested_max_tokens == [32_768, 16_384]
    assert len(events) == 2


async def test_chat_request_retries_only_once(monkeypatch):
    monkeypatch.setattr("providers.output_limits.DEFAULT_MAX_TOKENS", 32_768)
    provider = _ScriptedProvider(
        [_openai_limit_error("gpt-new"), _openai_limit_error("gpt-new")]
    )
    provider.model_name = "gpt-new"
    with pytest.raises(ProviderError):
        await _collect(provider)
    assert provider.requested_max_tokens == [32_768, 16_384]
