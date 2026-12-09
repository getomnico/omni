"""Unit tests for project instructions/context injection in chat system prompts."""

from datetime import UTC, datetime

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
        memories=["User prefers email."],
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


def test_chat_prompt_time_is_stable_within_the_hour():
    early = datetime(2026, 12, 9, 15, 2, tzinfo=UTC)
    late = datetime(2026, 12, 9, 15, 58, tzinfo=UTC)

    assert prompts._current_hour(None, early) == prompts._current_hour(None, late)
    assert (
        prompts._current_hour(None, early)
        == "Wednesday, December 09, 2026, between 15:00 and 16:00 UTC"
    )


def test_chat_prompt_time_uses_user_timezone():
    now = datetime(2026, 12, 9, 15, 2, tzinfo=UTC)

    assert (
        prompts._current_hour(UserConfiguration(timezone="Asia/Kolkata"), now)
        == "Wednesday, December 09, 2026, between 20:30 and 21:30 Asia/Kolkata"
    )
