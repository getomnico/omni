"""The `delegate` tool: runs independent tasks as parallel sub-agents."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from anthropic.types import ToolParam
from pydantic import ValidationError

import streaming.run as run_state
from config import (
    SUBAGENT_MAX_CONCURRENT,
    SUBAGENT_MAX_DELEGATE_CALLS,
    SUBAGENT_MAX_REPORT_WORDS,
    SUBAGENT_MAX_TASKS,
)
from db.model_providers import ModelRecord
from db.models import Source, UserConfiguration
from db.tool_approvals import (
    ToolApproval,
    ToolApprovalsRepository,
    ToolApprovalStatus,
)
from prompts import build_subagent_system_prompt
from provider_cache import ResolvedModel
from services.compaction import ConversationCompactor
from subagents.models import (
    DELEGATE_TOOL_NAME,
    DelegateInput,
    DelegateTask,
    SubagentOutcome,
    SubagentRun,
    SubagentStatus,
)
from subagents.repository import INTERRUPTED_ERROR, SubagentRunsRepository
from subagents.results import (
    ACTIVE_APPROVAL_STATUSES,
    delegate_result_content,
    outcome_from_run,
    stop_waiting_run,
)
from subagents.runner import SubagentRunner, SubagentToolset
from tools import ToolContext, ToolProgressEvent, ToolProgressSink, ToolResult
from tools.connector_handler import ToolsetSummary
from tools.meta_handler import loaded_tools_from_history

logger = logging.getLogger(__name__)


@dataclass
class BuiltSubagentTools:
    toolset: SubagentToolset
    sources: list[Source]
    toolsets: list[ToolsetSummary]


@dataclass
class DelegateDependencies:
    """Everything the `delegate` tool needs from the chat that calls it."""

    chat_id: str
    chat_user_id: str
    chat_model: ResolvedModel
    enabled_models: list[ModelRecord]
    resolve_model: Callable[[str], Awaitable[ResolvedModel | None]]
    build_tools: Callable[[set[str]], Awaitable[BuiltSubagentTools]]
    user_name: str | None
    user_email: str | None
    user_configuration: UserConfiguration | None
    include_web_search: bool
    include_fetch_web_page: bool
    redis_client: object | None
    runs_repo: SubagentRunsRepository
    compactor: ConversationCompactor
    approvals_repo: ToolApprovalsRepository


STOPPED_BY_USER_ERROR = "Stopped by the user."


@dataclass
class _PlannedTask:
    model: ResolvedModel
    allowed_tools: set[str] | None
    run: SubagentRun
    # Set when continuing a paused run: its approvals, with the user's answers.
    interventions: list[ToolApproval] | None = None


def _tool_description(
    enabled_models: list[ModelRecord], chat_model: ResolvedModel
) -> str:
    model_lines = []
    for model in enabled_models:
        marker = (
            " (this chat's model)" if model.id == chat_model.model_record_id else ""
        )
        model_lines.append(f"- `{model.id}`: {model.display_name}{marker}")
    models = "\n".join(model_lines) or f"- `{chat_model.model_record_id}`"
    return (
        "Run independent tasks in parallel. Each task is handled by a sub-agent "
        "with its own context and the same tools you have. Use this only for two "
        "or more independent pieces of work, such as researching each of several "
        "customers or comparing several documents. Don't use it for a single "
        "lookup or for steps that depend on each other's results.\n\n"
        "Sub-agents can't see this conversation. Write each task's instructions as "
        "a complete brief: the goal, every detail it needs (names, dates, IDs, "
        "links) and what its report should contain.\n\n"
        "Each sub-agent returns a written report and the search results it cited, "
        "which you can cite like your own. A sub-agent can fail or return a partial "
        "report; then decide whether to retry it, do the work yourself, or tell "
        "the user. When a sub-agent needs the user's approval or a new connection, "
        "the user is asked as for your own actions.\n\n"
        "Pick a model for a task with `model`. Leave it out to use this chat's "
        f"model. Enabled models:\n{models}\n\n"
        "Use `tools` to limit a sub-agent to the tool names you list. Leave it out "
        "to give it all of your tools."
    )


class DelegateToolHandler:
    def __init__(self, deps: DelegateDependencies) -> None:
        self.deps = deps
        self._enabled_model_ids = {model.id for model in deps.enabled_models}

    def get_tools(self) -> list[ToolParam]:
        return [
            {
                "name": DELEGATE_TOOL_NAME,
                "description": _tool_description(
                    self.deps.enabled_models, self.deps.chat_model
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "tasks": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": SUBAGENT_MAX_TASKS,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {
                                        "type": "string",
                                        "description": "A few words shown to the user, e.g. 'Acme renewal status'.",
                                    },
                                    "instructions": {
                                        "type": "string",
                                        "description": "The complete brief for the sub-agent.",
                                    },
                                    "model": {
                                        "type": "string",
                                        "description": "Id of an enabled model. Defaults to this chat's model.",
                                    },
                                    "tools": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "description": "Tool names the sub-agent may use. Leave it out or empty to allow all of yours.",
                                    },
                                },
                                "required": ["title", "instructions"],
                            },
                        }
                    },
                    "required": ["tasks"],
                },
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == DELEGATE_TOOL_NAME

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if context.tool_call_id is None:
            raise ValueError("delegate needs the id of its tool call")
        emit = context.emit_progress or (lambda _event: None)
        stored = await self.deps.runs_repo.list_for_delegate(
            self.deps.chat_id, context.tool_call_id
        )
        if stored:
            return await self._resume(stored, context, emit)
        try:
            parsed = DelegateInput.model_validate(tool_input)
        except ValidationError as error:
            return _error(f"Invalid delegate input: {error}")
        if len(parsed.tasks) > SUBAGENT_MAX_TASKS:
            return _error(
                f"delegate takes at most {SUBAGENT_MAX_TASKS} tasks per call; "
                f"you sent {len(parsed.tasks)}."
            )
        calls_so_far = (
            await self.deps.runs_repo.count_delegate_calls_since_last_user_message(
                self.deps.chat_id
            )
        )
        if calls_so_far >= SUBAGENT_MAX_DELEGATE_CALLS:
            return _error(
                f"delegate was already used {calls_so_far} times for this message, "
                "which is the limit. Do the remaining work yourself."
            )

        planned = [
            await self._plan(index, task, context.tool_call_id)
            for index, task in enumerate(parsed.tasks)
        ]
        for item in planned:
            _emit_started(emit, item)
        outcomes = await self._run_all(planned, context, emit)
        return await self._result(outcomes)

    async def _resume(
        self,
        stored: list[SubagentRun],
        context: ToolContext,
        emit: ToolProgressSink,
    ) -> ToolResult:
        """Run a `delegate` call again after its sub-agents paused for the
        user. Finished sub-agents return their saved reports; paused ones the
        user has answered continue from their transcripts."""
        outcomes: dict[str, SubagentOutcome] = {}
        to_continue: list[_PlannedTask] = []
        for run in stored:
            if run.status == SubagentStatus.RUNNING:
                await self.deps.runs_repo.finish(
                    run.id,
                    status=SubagentStatus.FAILED,
                    transcript=run.transcript,
                    report=None,
                    error=INTERRUPTED_ERROR,
                    input_tokens=run.input_tokens,
                    output_tokens=run.output_tokens,
                )
                run.status = SubagentStatus.FAILED
                run.error = INTERRUPTED_ERROR
            if run.status != SubagentStatus.WAITING_FOR_APPROVAL:
                outcomes[run.id] = outcome_from_run(run)
                continue
            interventions = await self.deps.approvals_repo.list_for_run(
                run.id, ACTIVE_APPROVAL_STATUSES
            )
            if not interventions:
                outcomes[run.id] = await self._stop_waiting(run, INTERRUPTED_ERROR)
                continue
            if all(
                approval.status == ToolApprovalStatus.PENDING
                for approval in interventions
            ):
                outcomes[run.id] = SubagentOutcome(
                    run_id=run.id,
                    title=run.title,
                    model_name=run.model_name or self.deps.chat_model.model_name,
                    status=SubagentStatus.WAITING_FOR_APPROVAL,
                    report=None,
                    error=None,
                    cited_results=[],
                    pending_approvals=interventions,
                )
                continue
            await self.deps.runs_repo.resume(run.id)
            to_continue.append(
                _PlannedTask(
                    model=await self._run_model(run),
                    allowed_tools=(
                        set(run.allowed_tools)
                        if run.allowed_tools is not None
                        else None
                    ),
                    run=run,
                    interventions=interventions,
                )
            )

        for item in to_continue:
            _emit_started(emit, item)
        for outcome in await self._run_all(to_continue, context, emit):
            outcomes[outcome.run_id] = outcome
        return await self._result([outcomes[run.id] for run in stored])

    async def _run_model(self, run: SubagentRun) -> ResolvedModel:
        if run.model_id is not None and run.model_id in self._enabled_model_ids:
            resolved = await self.deps.resolve_model(run.model_id)
            if resolved is not None:
                return resolved
        return self.deps.chat_model

    async def _stop_waiting(self, run: SubagentRun, error: str) -> SubagentOutcome:
        return await stop_waiting_run(
            run,
            error,
            runs_repo=self.deps.runs_repo,
            approvals_repo=self.deps.approvals_repo,
            resolved_by=self.deps.chat_user_id,
        )

    async def _result(self, outcomes: list[SubagentOutcome]) -> ToolResult:
        """The tool result, or the approvals the call now waits on. Stop ends
        paused sub-agents too, since nothing will resume them."""
        redis_client = self.deps.redis_client
        if redis_client is not None and await run_state.is_run_cancelled(
            redis_client, self.deps.chat_id
        ):
            stored = {
                run.id: run
                for run in await self.deps.runs_repo.list_for_chat(self.deps.chat_id)
            }
            outcomes = [
                (
                    await self._stop_waiting(
                        stored[outcome.run_id], STOPPED_BY_USER_ERROR
                    )
                    if outcome.status == SubagentStatus.WAITING_FOR_APPROVAL
                    else outcome
                )
                for outcome in outcomes
            ]
        pending = [
            approval for outcome in outcomes for approval in outcome.pending_approvals
        ]
        if pending:
            return ToolResult(content=[], pending_approvals=pending)
        content, is_error = delegate_result_content(outcomes)
        return ToolResult(content=list(content), is_error=is_error)

    async def _plan(
        self, index: int, task: DelegateTask, tool_call_id: str
    ) -> _PlannedTask:
        model = self.deps.chat_model
        if task.model is not None and task.model in self._enabled_model_ids:
            resolved = await self.deps.resolve_model(task.model)
            if resolved is not None:
                model = resolved
        # Models send an empty list to mean "no restriction"; a sub-agent with
        # no tools at all couldn't do its task.
        allowed_tools = (
            {name for name in task.tools if name != DELEGATE_TOOL_NAME}
            if task.tools
            else None
        )
        run = await self.deps.runs_repo.create(
            chat_id=self.deps.chat_id,
            tool_call_id=tool_call_id,
            task_index=index,
            title=task.title,
            instructions=task.instructions,
            model_id=model.model_record_id,
            model_name=model.model_name,
            allowed_tools=sorted(allowed_tools) if allowed_tools is not None else None,
        )
        return _PlannedTask(model=model, allowed_tools=allowed_tools, run=run)

    async def _run_all(
        self,
        planned: list[_PlannedTask],
        context: ToolContext,
        emit: ToolProgressSink,
    ) -> list[SubagentOutcome]:
        semaphore = asyncio.Semaphore(SUBAGENT_MAX_CONCURRENT)
        tasks = [
            asyncio.create_task(self._run_one(item, semaphore, context, emit))
            for item in planned
        ]
        watcher = asyncio.create_task(self._cancel_when_stopped(tasks))
        try:
            return list(await asyncio.gather(*tasks))
        finally:
            watcher.cancel()
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(watcher, *tasks, return_exceptions=True)

    async def _cancel_when_stopped(self, tasks: list[asyncio.Task]) -> None:
        redis_client = self.deps.redis_client
        if redis_client is None:
            return
        while not all(task.done() for task in tasks):
            if await run_state.is_run_cancelled(redis_client, self.deps.chat_id):
                for task in tasks:
                    task.cancel()
                return
            await asyncio.sleep(run_state._CANCEL_CHECK_INTERVAL_SECONDS)

    async def _run_one(
        self,
        item: _PlannedTask,
        semaphore: asyncio.Semaphore,
        context: ToolContext,
        emit: ToolProgressSink,
    ) -> SubagentOutcome:
        run = item.run

        def emit_step(step: dict[str, object]) -> None:
            emit(
                ToolProgressEvent(
                    "subagent_step",
                    {"tool_call_id": run.tool_call_id, "run_id": run.id, **step},
                )
            )

        try:
            async with semaphore:
                runner = await self._build_runner(item, context, emit_step)
                outcome = await runner.execute()
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            outcome = await self._finish_without_running(
                item, SubagentStatus.STOPPED, STOPPED_BY_USER_ERROR
            )
        except Exception as error:
            logger.exception("Could not start sub-agent %s", run.id)
            outcome = await self._finish_without_running(
                item, SubagentStatus.FAILED, f"Could not start: {error}"
            )

        if outcome.status == SubagentStatus.WAITING_FOR_APPROVAL:
            emit(
                ToolProgressEvent(
                    "subagent_waiting",
                    {
                        "tool_call_id": run.tool_call_id,
                        "run_id": run.id,
                        "approval_ids": [
                            approval.id for approval in outcome.pending_approvals
                        ],
                    },
                )
            )
            return outcome
        emit(
            ToolProgressEvent(
                "subagent_finished",
                {
                    "tool_call_id": run.tool_call_id,
                    "run_id": run.id,
                    "status": outcome.status.value,
                    "error": outcome.error,
                },
            )
        )
        return outcome

    async def _build_runner(
        self,
        item: _PlannedTask,
        context: ToolContext,
        emit_step: Callable[[dict[str, object]], None],
    ) -> SubagentRunner:
        deps = self.deps
        loaded: set[str] = set()
        built = await deps.build_tools(loaded)
        connector_handler = built.toolset.connector_handler
        if connector_handler is not None:
            if item.allowed_tools is not None:
                loaded.update(
                    name
                    for name in item.allowed_tools
                    if name in connector_handler.actions
                )
            # A resumed sub-agent must still offer the tools it loaded before
            # it paused, or the call the user just approved can't run.
            loaded.update(
                loaded_tools_from_history(item.run.transcript, connector_handler)
            )
        system_prompt = build_subagent_system_prompt(
            [s for s in built.sources if s.is_active and not s.is_deleted],
            toolsets=built.toolsets,
            user_name=deps.user_name,
            user_email=deps.user_email,
            user_configuration=deps.user_configuration,
            include_web_search=deps.include_web_search,
            include_fetch_web_page=deps.include_fetch_web_page,
            workspace_dir=f"subagents/{item.run.id}/",
            max_words=SUBAGENT_MAX_REPORT_WORDS,
        )
        return SubagentRunner(
            run=item.run,
            model=item.model,
            toolset=built.toolset,
            allowed_tools=item.allowed_tools,
            system_prompt=system_prompt,
            tool_context=context,
            chat_user_id=deps.chat_user_id,
            emit_step=emit_step,
            runs_repo=deps.runs_repo,
            compactor=deps.compactor,
            approvals_repo=deps.approvals_repo,
            redis_client=deps.redis_client,
            pending_interventions=item.interventions,
        )

    async def _finish_without_running(
        self, item: _PlannedTask, status: SubagentStatus, error: str
    ) -> SubagentOutcome:
        await self.deps.runs_repo.finish(
            item.run.id,
            status=status,
            transcript=item.run.transcript,
            report=None,
            error=error,
            input_tokens=item.run.input_tokens,
            output_tokens=item.run.output_tokens,
        )
        return SubagentOutcome(
            run_id=item.run.id,
            title=item.run.title,
            model_name=item.model.model_name,
            status=status,
            report=None,
            error=error,
            cited_results=[],
            pending_approvals=[],
        )


def _emit_started(emit: ToolProgressSink, item: _PlannedTask) -> None:
    emit(
        ToolProgressEvent(
            "subagent_started",
            {
                "tool_call_id": item.run.tool_call_id,
                "run_id": item.run.id,
                "task_index": item.run.task_index,
                "title": item.run.title,
                "model_id": item.model.model_record_id,
                "model_name": item.model.model_name,
                "resumed": item.interventions is not None,
            },
        )
    )


def _error(message: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": message}], is_error=True)
