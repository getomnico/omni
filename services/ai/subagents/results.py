"""Builds the results of the sub-agent tools from sub-agent outcomes.

Kept apart from the handler so the agent loop can end a paused call without
importing the sub-agent runner, which imports the loop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from anthropic.types import (
    ContentBlockParam,
    MessageParam,
    SearchResultBlockParam,
    TextBlockParam,
    ToolResultBlockParam,
)

from db.tool_approvals import ToolApprovalsRepository, ToolApprovalStatus
from subagents.models import SubagentOutcome, SubagentRun, SubagentStatus
from subagents.repository import SubagentRunsRepository

MAX_CITED_RESULTS = 20

INTERRUPTED_BY_USER_ERROR = (
    "Interrupted: the user sent a new message before answering this "
    "sub-agent's request for approval or a connection."
)

_STATUS_LABELS = {
    SubagentStatus.COMPLETED: "done",
    SubagentStatus.PARTIAL: "partial: stopped early, the report may be incomplete",
    SubagentStatus.FAILED: "failed",
    SubagentStatus.STOPPED: "stopped by the user",
    SubagentStatus.WAITING_FOR_APPROVAL: "waiting for approval",
    SubagentStatus.RUNNING: "running",
}

# Statuses of a sub-agent's approvals that still hold its run paused or let
# it continue. Expired and completed ones no longer count.
ACTIVE_APPROVAL_STATUSES = {
    ToolApprovalStatus.PENDING,
    ToolApprovalStatus.APPROVED,
    ToolApprovalStatus.DENIED,
}


def _content_blocks(message: MessageParam) -> list[ContentBlockParam]:
    content = message["content"]
    if isinstance(content, str):
        return []
    return list(cast(list[ContentBlockParam], content))


def _joined_text(blocks: list[ContentBlockParam]) -> str | None:
    text = "".join(
        cast(TextBlockParam, block)["text"]
        for block in blocks
        if block["type"] == "text"
    ).strip()
    return text or None


def report_message(transcript: list[MessageParam]) -> MessageParam | None:
    for message in reversed(transcript):
        if message["role"] != "assistant":
            continue
        if _joined_text(_content_blocks(message)) is not None:
            return message
    return None


def latest_text(transcript: list[MessageParam]) -> str | None:
    message = report_message(transcript)
    if message is None:
        return None
    return _joined_text(_content_blocks(message))


def cited_results(transcript: list[MessageParam]) -> list[SearchResultBlockParam]:
    """Search results the report cites, in the order it first cites them."""
    message = report_message(transcript)
    if message is None:
        return []
    search_results: dict[str, SearchResultBlockParam] = {}
    for entry in transcript:
        if entry["role"] != "user":
            continue
        for block in _content_blocks(entry):
            if block["type"] != "tool_result":
                continue
            content = cast(ToolResultBlockParam, block).get("content")
            if content is None or isinstance(content, str):
                continue
            for item in content:
                if item["type"] == "search_result":
                    search_result = cast(SearchResultBlockParam, item)
                    search_results.setdefault(search_result["source"], search_result)
    cited_sources: list[str] = []
    for block in _content_blocks(message):
        if block["type"] != "text":
            continue
        for citation in cast(TextBlockParam, block).get("citations") or []:
            if citation["type"] != "search_result_location":
                continue
            source = citation["source"]
            if source in search_results and source not in cited_sources:
                cited_sources.append(source)
    return [search_results[source] for source in cited_sources][:MAX_CITED_RESULTS]


def outcome_from_run(run: SubagentRun) -> SubagentOutcome:
    """The outcome of a run that has already ended."""
    return SubagentOutcome(
        run_id=run.id,
        title=run.title,
        model_name=run.model_name or "unknown",
        status=run.status,
        report=run.report,
        error=run.error,
        cited_results=cited_results(run.transcript),
        pending_approvals=[],
    )


def _report_blocks(
    label: str, outcome: SubagentOutcome
) -> list[TextBlockParam | SearchResultBlockParam]:
    lines = [
        f"## {label}: {outcome.title}",
        f"Status: {_STATUS_LABELS[outcome.status]} (model: {outcome.model_name})",
    ]
    if outcome.error:
        lines.append(f"Problem: {outcome.error}")
    lines.append("")
    lines.append(outcome.report or "No report.")
    return [TextBlockParam(type="text", text="\n".join(lines)), *outcome.cited_results]


def delegate_result_content(
    outcomes: list[SubagentOutcome],
) -> tuple[list[TextBlockParam | SearchResultBlockParam], bool]:
    """The reports of a call's sub-agents, and whether every one failed."""
    content: list[TextBlockParam | SearchResultBlockParam] = [
        TextBlockParam(
            type="text",
            text=(
                f"Reports from {len(outcomes)} sub-agent(s). The search results "
                "each one cited follow its report; cite them like your own."
            ),
        )
    ]
    for index, outcome in enumerate(outcomes, start=1):
        content.extend(_report_blocks(f"Sub-agent {index}", outcome))
    all_failed = all(outcome.status == SubagentStatus.FAILED for outcome in outcomes)
    return content, all_failed


@dataclass
class SubagentStatusLine:
    """A sub-agent that hasn't reported yet, as a wait result lists it."""

    run_id: str
    title: str
    status: SubagentStatus
    activity: str | None
    waiting_for_you: bool


@dataclass
class SubagentMessage:
    run_id: str
    title: str
    text: str


def wait_result_content(
    messages: list[SubagentMessage],
    finished: list[SubagentOutcome],
    unfinished: list[SubagentStatusLine],
    *,
    user_message_waiting: bool,
) -> list[TextBlockParam | SearchResultBlockParam]:
    """A `wait_for_subagents` result: what sub-agents sent and the reports of
    the ones that finished since the last wait, then the state of the rest."""
    content: list[TextBlockParam | SearchResultBlockParam] = []
    if messages:
        content.append(
            TextBlockParam(
                type="text",
                text="\n\n".join(
                    f"## Message from {message.title} ({message.run_id})\n\n"
                    f"{message.text}"
                    for message in messages
                ),
            )
        )
    if finished:
        content.append(
            TextBlockParam(
                type="text",
                text=(
                    f"{len(finished)} sub-agent(s) finished since you last checked. "
                    "The search results each one cited follow its report; cite "
                    "them like your own."
                ),
            )
        )
        for outcome in finished:
            content.extend(_report_blocks(f"Sub-agent {outcome.run_id}", outcome))
    if user_message_waiting:
        content.append(
            TextBlockParam(
                type="text",
                text="The user sent a new message, which follows this result.",
            )
        )
    if not content:
        content.append(
            TextBlockParam(
                type="text",
                text=(
                    "Nothing new in that time."
                    if unfinished
                    else "No sub-agents are running."
                ),
            )
        )

    if unfinished:
        lines = ["Still working:"]
        for line in unfinished:
            state = _STATUS_LABELS[line.status]
            if line.waiting_for_you:
                state = "waiting for a message from you"
            elif line.status == SubagentStatus.RUNNING and line.activity:
                state = f"{state}, last step: {line.activity}"
            lines.append(f"- {line.title} ({line.run_id}): {state}")
        lines.append("")
        lines.append(
            "Send a sub-agent a message with message_subagent, and call "
            "wait_for_subagents to get the rest. Until every sub-agent has "
            "finished you can only use the sub-agent tools."
        )
        content.append(TextBlockParam(type="text", text="\n".join(lines)))
    return content


async def stop_waiting_run(
    run: SubagentRun,
    error: str,
    *,
    runs_repo: SubagentRunsRepository,
    approvals_repo: ToolApprovalsRepository,
    resolved_by: str,
) -> SubagentOutcome:
    """End a paused run without running it again, and expire what it was
    waiting on."""
    for approval in await approvals_repo.list_for_run(run.id, ACTIVE_APPROVAL_STATUSES):
        await approvals_repo.update_status(
            approval.id, ToolApprovalStatus.EXPIRED, resolved_by
        )
    report = latest_text(run.transcript)
    await runs_repo.finish(
        run.id,
        status=SubagentStatus.STOPPED,
        transcript=run.transcript,
        report=report,
        error=error,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
    )
    return SubagentOutcome(
        run_id=run.id,
        title=run.title,
        model_name=run.model_name or "unknown",
        status=SubagentStatus.STOPPED,
        report=report,
        error=error,
        cited_results=cited_results(run.transcript),
        pending_approvals=[],
    )


async def end_interrupted_call(
    chat_id: str,
    tool_call_id: str,
    *,
    resolved_by: str,
    runs_repo: SubagentRunsRepository | None = None,
    approvals_repo: ToolApprovalsRepository | None = None,
) -> list[SubagentOutcome]:
    """End a sub-agent tool call that the user moved past while some of its
    sub-agents waited for them. Paused sub-agents end with a note that they
    were interrupted; finished ones keep their reports."""
    runs_repo = runs_repo or SubagentRunsRepository()
    approvals_repo = approvals_repo or ToolApprovalsRepository()
    outcomes: list[SubagentOutcome] = []
    for run in await runs_repo.list_for_call(chat_id, tool_call_id):
        if run.status in (SubagentStatus.WAITING_FOR_APPROVAL, SubagentStatus.RUNNING):
            outcomes.append(
                await stop_waiting_run(
                    run,
                    INTERRUPTED_BY_USER_ERROR,
                    runs_repo=runs_repo,
                    approvals_repo=approvals_repo,
                    resolved_by=resolved_by,
                )
            )
        else:
            outcomes.append(outcome_from_run(run))
    return outcomes


async def interrupted_call_result(
    chat_id: str, tool_call_id: str, *, resolved_by: str
) -> ToolResultBlockParam:
    outcomes = await end_interrupted_call(
        chat_id, tool_call_id, resolved_by=resolved_by
    )
    content, is_error = delegate_result_content(outcomes)
    return ToolResultBlockParam(
        type="tool_result",
        tool_use_id=tool_call_id,
        content=content,
        is_error=is_error,
    )
