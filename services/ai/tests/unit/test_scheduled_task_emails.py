from datetime import UTC, datetime

import pytest

from scheduled_tasks.emails import Email, compose, render
from scheduled_tasks.models import (
    EmailWhen,
    Recurring,
    RunStatus,
    RunTrigger,
    ScheduledTask,
    ScheduledTaskRun,
    TaskStatus,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 29, 8, tzinfo=UTC)


def a_task(status: TaskStatus = TaskStatus.ACTIVE) -> ScheduledTask:
    return ScheduledTask(
        id="task1",
        user_id="user1",
        project_id=None,
        name="Morning brief",
        instructions="Summarise what's new.",
        schedule=Recurring(cron="0 8 * * *", timezone="UTC"),
        model_id=None,
        status=status,
        email_when=EmailWhen.EVERY_RUN,
        next_run_at=NOW,
        consecutive_failures=0,
        is_deleted=False,
    )


def a_run(status: RunStatus, error: str | None = None) -> ScheduledTaskRun:
    return ScheduledTaskRun(
        id="run1",
        task_id="task1",
        chat_id="chat1",
        trigger=RunTrigger.SCHEDULE,
        status=status,
        scheduled_for=NOW,
        error=error,
        started_at=NOW,
        finished_at=NOW,
    )


def test_a_waiting_run_links_to_its_chat():
    email = compose(a_task(), a_run(RunStatus.WAITING), None)
    assert (email.subject, email.path) == ("Morning brief needs you", "/chat/chat1")


def test_a_failure_says_why_and_that_the_task_was_paused():
    failed = a_run(RunStatus.FAILED, error="The provider didn't respond.")
    assert "The provider didn't respond." in compose(a_task(), failed, None).body
    assert "paused" not in compose(a_task(), failed, None).body
    assert "paused" in compose(a_task(TaskStatus.PAUSED), failed, None).body


def test_a_stopped_run_sends_nothing():
    assert compose(a_task(), a_run(RunStatus.STOPPED), None) is None


def test_the_answer_is_formatted_without_letting_its_html_or_pictures_through():
    body = "**Two** meetings\n\n<script>x</script>\n\n![p](https://evil.test/p.png)"
    text, markup = render(
        Email("Brief", body, "Open the chat", "/chat/c1"), "https://omni.test/"
    )
    assert "<strong>Two</strong>" in markup
    assert "<script>" not in markup
    assert "<img" not in markup
    assert 'href="https://omni.test/chat/c1"' in markup
    assert text.endswith("Open the chat: https://omni.test/chat/c1")


def test_without_an_app_url_there_is_no_link():
    text, markup = render(Email("Brief", "Hi", "Open the chat", "/chat/c1"), None)
    assert "Open the chat" not in text + markup
