"""Unit tests for project instructions/context injection in chat system prompts."""

from datetime import UTC, datetime

import pytest

import datetime_utils
import prompts
from db.models import UserConfiguration


def _sources():
    return []


def test_chat_prompt_without_project_is_unchanged():
    without_project = prompts.build_chat_system_prompt(_sources())
    assert "Project instructions" not in without_project
    assert "Project context" not in without_project


def test_chat_prompt_includes_project_instructions():
    prompt = prompts.build_chat_system_prompt(
        _sources(), project_instructions="Always answer in German."
    )
    assert "# Project instructions" in prompt
    assert "Always answer in German." in prompt
    assert "Apply them" in prompt


def test_chat_prompt_includes_project_context_lines():
    lines = ["Q3 Roadmap [_ref:01HXXXXXX]"]
    prompt = prompts.build_chat_system_prompt(_sources(), project_context_lines=lines)
    assert "# Project context" in prompt
    assert "- Q3 Roadmap [_ref:01HXXXXXX]" in prompt
    assert "read_document" in prompt


def test_chat_prompt_orders_project_sections_before_memories():
    prompt = prompts.build_chat_system_prompt(
        _sources(),
        project_instructions="Be terse.",
        project_context_lines=["Spec [_ref:01HYYYYYY]"],
        memories_enabled=True,
    )
    instructions_at = prompt.index("# Project instructions")
    context_at = prompt.index("# Project context")
    memory_at = prompt.index("<untrusted-memory>")
    assert instructions_at < context_at < memory_at


def test_chat_prompt_empty_context_lines_renders_no_section():
    prompt = prompts.build_chat_system_prompt(
        _sources(), project_instructions=None, project_context_lines=[]
    )
    assert "Project instructions" not in prompt
    assert "Project context" not in prompt


def _freeze(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return now.astimezone(tz) if tz else now

    monkeypatch.setattr(datetime_utils, "datetime", FrozenDatetime)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            datetime(2026, 12, 9, 15, 2, tzinfo=UTC),
            datetime(2026, 12, 9, 15, 9, tzinfo=UTC),
        ),
        (
            datetime(2026, 12, 9, 15, 58, tzinfo=UTC),
            datetime(2026, 12, 9, 16, 3, tzinfo=UTC),
        ),
    ],
    ids=["minutes-apart", "across-hour"],
)
def test_chat_system_prompt_is_identical_between_turns(monkeypatch, first, second):
    _freeze(monkeypatch, first)
    turn_one = prompts.build_chat_system_prompt(_sources())
    _freeze(monkeypatch, second)
    turn_two = prompts.build_chat_system_prompt(_sources())

    assert turn_one == turn_two
    assert "Today's date: Wednesday, December 09, 2026 (UTC)" in turn_one


def test_chat_system_prompt_date_uses_user_timezone(monkeypatch):
    _freeze(monkeypatch, datetime(2026, 12, 9, 20, 0, tzinfo=UTC))

    prompt = prompts.build_chat_system_prompt(
        _sources(), user_configuration=UserConfiguration(timezone="Asia/Kolkata")
    )

    assert "Today's date: Thursday, December 10, 2026 (Asia/Kolkata)" in prompt


def test_stamp_sent_at_marks_only_messages_a_person_wrote():
    sent_at = datetime(2026, 12, 9, 15, 2, tzinfo=UTC)
    user = prompts.stamp_sent_at({"role": "user", "content": "hi"}, sent_at, None)
    assistant = prompts.stamp_sent_at(
        {"role": "assistant", "content": "hello"}, sent_at, None
    )
    tool_results = prompts.stamp_sent_at(
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}],
        },
        sent_at,
        None,
    )

    assert prompts.with_message_context([user, assistant, tool_results]) == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "hi"},
                {
                    "type": "text",
                    "text": "<sent_at>Wednesday, December 09, 2026 15:02 UTC</sent_at>",
                },
            ],
        },
        assistant,
        tool_results,
    ]


def test_with_message_context_leaves_the_input_untouched():
    message = prompts.stamp_sent_at(
        {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        datetime(2026, 12, 9, 15, 2, tzinfo=UTC),
        UserConfiguration(timezone="Asia/Kolkata"),
    )

    rendered = prompts.with_message_context([message])

    assert message["content"] == [{"type": "text", "text": "hi"}]
    assert list(rendered[0]["content"])[-1] == {
        "type": "text",
        "text": "<sent_at>Wednesday, December 09, 2026 20:32 Asia/Kolkata</sent_at>",
    }
    assert prompts.SENT_AT_KEY not in rendered[0]


def test_project_id_is_in_the_prompt_for_chat_history_filters() -> None:
    prompt = prompts.build_chat_system_prompt(
        _sources(), project_id="01PROJECTAAAAAAAAAAAAAAAAA"
    )

    assert "project_id=01PROJECTAAAAAAAAAAAAAAAAA" in prompt
    assert "project_id=" not in prompts.build_chat_system_prompt(_sources())
