"""Emails to the owner of a scheduled task about how a run ended."""

from __future__ import annotations

import html
import logging
import os
from dataclasses import dataclass

from markdown_it import MarkdownIt

from db import MessagesRepository, UsersRepository
from email_service.sender import EmailSender
from scheduled_tasks.models import (
    EmailWhen,
    RunStatus,
    RunTrigger,
    ScheduledTask,
    ScheduledTaskRun,
    TaskStatus,
)

logger = logging.getLogger(__name__)

# A picture is loaded from wherever its address points as soon as the email is opened,
# and text from a document could have put that address there.
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")


@dataclass(frozen=True)
class Email:
    subject: str
    body: str
    link_label: str
    path: str


async def email_owner(task: ScheduledTask, run: ScheduledTaskRun) -> None:
    # Someone who starts a run by hand is there to see how it ends.
    if run.trigger is RunTrigger.MANUAL or task.is_deleted:
        return
    if task.email_when is EmailWhen.NEVER:
        return
    if run.status is RunStatus.COMPLETED and task.email_when is not EmailWhen.EVERY_RUN:
        return
    answer = (
        await _answer(run.chat_id)
        if run.status is RunStatus.COMPLETED and run.chat_id is not None
        else None
    )
    email = compose(task, run, answer)
    owner = await UsersRepository().find_by_id(task.user_id)
    if email is None or owner is None:
        return
    text, markup = render(email, os.environ.get("APP_URL"))
    result = await EmailSender().send(owner.email, email.subject, markup, text)
    if not result.success:
        logger.warning("Email about scheduled run %s: %s", run.id, result.error)


def compose(
    task: ScheduledTask, run: ScheduledTaskRun, answer: str | None
) -> Email | None:
    """What to say about the run. None if it ended in a way that needs no email."""
    task_path = f"/scheduled/{task.id}"
    chat_path = f"/chat/{run.chat_id}" if run.chat_id is not None else task_path
    if run.status is RunStatus.WAITING:
        return Email(
            subject=f"{task.name} needs you",
            body="Omni stopped partway through this task and is waiting for your answer.",
            link_label="Open the chat",
            path=chat_path,
        )
    if run.status is RunStatus.FAILED:
        body = f"This task couldn't finish: {run.error or 'Unknown error'}"
        if task.status is TaskStatus.PAUSED:
            body += (
                "\n\nIt failed several times in a row, so Omni paused it. "
                "You can turn it back on from its page."
            )
        return Email(
            subject=f"{task.name} failed",
            body=body,
            link_label="Open the task",
            path=task_path,
        )
    if run.status is RunStatus.COMPLETED:
        return Email(
            subject=task.name,
            body=answer or "The task finished without a written answer.",
            link_label="Open the chat",
            path=chat_path,
        )
    return None


def render(email: Email, app_url: str | None) -> tuple[str, str]:
    """The email as plain text and as HTML."""
    text = email.body
    content = _MARKDOWN.render(email.body)
    if app_url:
        url = app_url.rstrip("/") + email.path
        text += f"\n\n{email.link_label}: {url}"
        content += (
            f'<p><a href="{html.escape(url)}">{html.escape(email.link_label)}</a></p>'
        )
    markup = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; line-height: 1.6; color: #1f1e1c; max-width: 600px; margin: 0 auto; padding: 20px;">
{content}
</body>
</html>"""
    return text, markup


async def _answer(chat_id: str) -> str | None:
    for message in reversed(await MessagesRepository().get_active_path(chat_id)):
        if message.message["role"] != "assistant":
            continue
        content = message.message["content"]
        if isinstance(content, str):
            return content
        text = "\n\n".join(
            block["text"] for block in content if block["type"] == "text"
        )
        return text or None
    return None
