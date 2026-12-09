import pytest

from providers.anthropic import AnthropicProvider
from providers.openai import OpenAIProvider
from services.compaction import DEFAULT_OUTPUT_RESERVE_TOKENS, ConversationCompactor

pytestmark = pytest.mark.unit


def _compactor() -> ConversationCompactor:
    return ConversationCompactor(OpenAIProvider.__new__(OpenAIProvider))


def test_output_tokens_use_default_when_context_has_room(monkeypatch):
    monkeypatch.setattr("services.compaction.DEFAULT_MAX_TOKENS", 32_768)

    max_tokens = _compactor().output_tokens_for_request(
        [{"role": "user", "content": "hi"}], None, "system", 200_000
    )

    assert max_tokens == 32_768


def test_output_tokens_shrink_to_room_left_in_context(monkeypatch):
    monkeypatch.setattr("services.compaction.DEFAULT_MAX_TOKENS", 32_768)
    messages = [{"role": "user", "content": "x" * 400_000}]

    max_tokens = _compactor().output_tokens_for_request(messages, None, None, 128_000)

    assert max_tokens == 128_000 - 100_000 - 12_800


def test_output_tokens_keep_compaction_reserve_when_context_is_full(monkeypatch):
    monkeypatch.setattr("services.compaction.DEFAULT_MAX_TOKENS", 32_768)
    messages = [{"role": "user", "content": "x" * 600_000}]

    max_tokens = _compactor().output_tokens_for_request(messages, None, None, 128_000)

    assert max_tokens == DEFAULT_OUTPUT_RESERVE_TOKENS


def test_output_tokens_respect_configured_default(monkeypatch):
    monkeypatch.setattr("services.compaction.DEFAULT_MAX_TOKENS", 2_000)

    max_tokens = _compactor().output_tokens_for_request(
        [{"role": "user", "content": "hi"}], None, None, 200_000
    )

    assert max_tokens == 2_000


def test_only_anthropic_requires_max_tokens():
    assert AnthropicProvider(
        api_key="test", model="claude-sonnet-5"
    ).requires_max_tokens
    assert not OpenAIProvider.__new__(OpenAIProvider).requires_max_tokens
