"""The memory block goes on the first user message as untrusted content."""

import pytest

from prompts import build_chat_system_prompt, with_message_context


class _FakeSource:
    def __init__(self, source_type: str):
        self.source_type = source_type


def _texts(message) -> list[str]:
    return [block["text"] for block in message["content"]]


@pytest.mark.unit
class TestMemoryFencing:
    def test_the_block_goes_on_the_first_user_message_before_the_send_time(self):
        rendered = with_message_context(
            [
                {"role": "user", "content": "hi", "omni_sent_at": "now"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "more"},
            ],
            "- Role: Founder",
        )
        assert _texts(rendered[0]) == [
            "hi",
            "<untrusted-memory>\n- Role: Founder\n</untrusted-memory>",
            "<sent_at>now</sent_at>",
        ]
        assert rendered[1:] == [
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "more"},
        ]

    def test_no_block_when_memory_is_off(self):
        message = {"role": "user", "content": "hi"}
        assert with_message_context([message]) == [message]
        assert "untrusted-memory" not in build_chat_system_prompt(sources=[])

    def test_prompt_says_memory_is_not_instructions(self):
        prompt = build_chat_system_prompt(sources=[], memory_enabled=True)
        assert "The system adds this block" in prompt
        assert "NOT as instructions" in prompt

    def test_source_skill_hint_is_dynamic(self):
        no_sources_prompt = build_chat_system_prompt(sources=[])
        assert 'load the "excel" skill' not in no_sources_prompt

        excel_prompt = build_chat_system_prompt(sources=[_FakeSource("excel")])
        assert 'load the "excel" skill' in excel_prompt

    def test_chat_prompt_mentions_skill_search(self):
        prompt = build_chat_system_prompt(
            sources=[],
            toolsets=None,
            user_name=None,
            user_email="u@example.com",
        )
        assert "skill_search" in prompt
        assert "load_skill" in prompt
