"""Runs a chat's sub-agents in the background for the length of a chat run.

`delegate` starts sub-agents here and returns at once, and
the main agent's `wait` waits here for them. The supervisor belongs to the chat
run, not to a tool call, so sub-agents keep running while the main agent
thinks and calls other tools.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from dataclasses import dataclass, field

import streaming.run as run_state
from config import (
    SUBAGENT_MAX_CONCURRENT,
    SUBAGENT_MAX_CONCURRENT_GLOBAL,
    SUBAGENT_MAX_REPORT_WORDS,
)
from db.tool_approvals import ToolApproval, ToolApprovalStatus
from prompts import build_subagent_system_prompt
from provider_cache import ResolvedModel
from subagents.channel import MainAgentChannel, MessageLimitError
from subagents.dependencies import DelegateDependencies
from subagents.models import SubagentOutcome, SubagentRun, SubagentStatus
from subagents.repository import INTERRUPTED_ERROR
from subagents.results import (
    ACTIVE_APPROVAL_STATUSES,
    SubagentMessage,
    SubagentStatusLine,
    outcome_from_run,
    stop_waiting_run,
    wait_result_content,
)
from subagents.runner import StepEmitter, SubagentRunner
from tools import ToolContext, ToolProgressEvent, ToolResult
from tools.meta_handler import loaded_tools_from_history
from tools.toolsets import toolset_for_tool

logger = logging.getLogger(__name__)

STOPPED_BY_USER_ERROR = "Stopped by the user."
UNSAVED_ERROR = (
    "The sub-agent ended, but saving its result failed, so its report is lost."
)

# Caps running sub-agents across every chat in this process. A chat takes its
# own slot first, so its queued sub-agents never hold a global one.
_process_slots = asyncio.Semaphore(SUBAGENT_MAX_CONCURRENT_GLOBAL)


def _error(message: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": message}], is_error=True)


@dataclass
class PlannedSubagent:
    model: ResolvedModel
    allowed_tools: set[str] | None
    run: SubagentRun
    # Set when continuing a paused run: its approvals, with the user's answers.
    interventions: list[ToolApproval] | None = None


@dataclass
class _Tracked:
    planned: PlannedSubagent
    channel: MainAgentChannel
    task: asyncio.Task[SubagentOutcome] | None = None
    outcome: SubagentOutcome | None = None
    delivered: bool = False
    activity: str | None = None

    @property
    def running(self) -> bool:
        # A task that ended without an outcome isn't running either, or a
        # wait for it would never return.
        return self.outcome is None and (self.task is None or not self.task.done())

    @property
    def paused(self) -> bool:
        return (
            self.outcome is not None
            and self.outcome.status == SubagentStatus.WAITING_FOR_APPROVAL
        )

    @property
    def undelivered(self) -> bool:
        return self.outcome is not None and not self.paused and not self.delivered

    @property
    def has_news(self) -> bool:
        """Whether the main agent's wait should return for this sub-agent."""
        return (
            self.undelivered
            or bool(self.channel.outbox)
            or (self.channel.waiting and not self.channel.waiting_announced)
        )


@dataclass
class SubagentSupervisor:
    deps: DelegateDependencies
    # Every progress event of every sub-agent. The chat's agent loop drains it
    # into the chat's event stream.
    progress: asyncio.Queue[ToolProgressEvent] = field(default_factory=asyncio.Queue)
    _tracked: dict[str, _Tracked] = field(default_factory=dict)
    _semaphore: asyncio.Semaphore = field(
        default_factory=lambda: asyncio.Semaphore(SUBAGENT_MAX_CONCURRENT)
    )
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _watcher: asyncio.Task[None] | None = None

    def is_live(self) -> bool:
        """Whether a sub-agent is running or paused for the user. The main
        agent then gets only the sub-agent tools."""
        return any(item.running or item.paused for item in self._tracked.values())

    def needs_wait(self) -> bool:
        """Whether the main agent must wait before it may end its turn."""
        return any(
            item.running or item.paused or item.undelivered
            for item in self._tracked.values()
        )

    def start(self, planned: list[PlannedSubagent], context: ToolContext) -> None:
        for item in planned:
            self._emit_started(item)
            tracked = self._track(item)
            tracked.task = asyncio.create_task(self._run_one(tracked, context))
        if self._watcher is None or self._watcher.done():
            self._watcher = asyncio.create_task(self._cancel_when_stopped())

    async def adopt(self, tool_call_id: str, context: ToolContext) -> None:
        """Take over the stored runs a resumed call waits on. Finished ones are
        delivered by the next wait; paused ones the user has answered continue
        from their transcripts."""
        to_continue: list[PlannedSubagent] = []
        for run in await self.deps.runs_repo.list_for_call(
            self.deps.chat_id, tool_call_id
        ):
            if run.id in self._tracked:
                continue
            planned = PlannedSubagent(
                model=await self._run_model(run),
                allowed_tools=(
                    set(run.allowed_tools) if run.allowed_tools is not None else None
                ),
                run=run,
            )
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
                self._track(planned, outcome=outcome_from_run(run))
                continue
            interventions = await self.deps.approvals_repo.list_for_run(
                run.id, ACTIVE_APPROVAL_STATUSES
            )
            if not interventions:
                self._track(
                    planned,
                    await self._stop_waiting(run, INTERRUPTED_ERROR),
                )
                continue
            if all(
                approval.status == ToolApprovalStatus.PENDING
                for approval in interventions
            ):
                self._track(
                    planned,
                    SubagentOutcome(
                        run_id=run.id,
                        title=run.title,
                        model_name=planned.model.model_name,
                        status=SubagentStatus.WAITING_FOR_APPROVAL,
                        report=None,
                        error=None,
                        cited_results=[],
                        pending_approvals=interventions,
                    ),
                )
                continue
            await self.deps.runs_repo.resume(run.id)
            planned.interventions = interventions
            to_continue.append(planned)
        self.start(to_continue, context)

    async def wait(
        self,
        tool_call_id: str,
        timeout_seconds: float | None,
        subagent_ids: set[str] | None = None,
    ) -> ToolResult:
        """Wait until a sub-agent finishes or has news, the user sends a
        message, or the timeout passes. With `subagent_ids`, only those
        sub-agents end the wait, though the result has every sub-agent's news.
        When nothing runs any more and some sub-agents wait for the user, end
        the chat run for them; running this call again later continues them."""
        if subagent_ids is not None:
            unknown = sorted(subagent_ids - self._tracked.keys())
            if unknown:
                return self._unknown_ids_error(unknown)
        loop = asyncio.get_running_loop()
        deadline = None if timeout_seconds is None else loop.time() + timeout_seconds
        while True:
            self._changed.clear()
            watched = [
                item
                for run_id, item in self._tracked.items()
                if subagent_ids is None or run_id in subagent_ids
            ]
            if any(item.has_news for item in watched):
                return self._deliver(user_message_waiting=False)
            if not any(item.running for item in watched):
                if any(item.running for item in self._tracked.values()):
                    # The listed sub-agents are done; the others still run.
                    return self._deliver(user_message_waiting=False)
                paused = [item for item in self._tracked.values() if item.paused]
                if paused:
                    return await self._pause_for_user(tool_call_id, paused)
                return self._deliver(user_message_waiting=False)
            if await self._user_message_waiting():
                return self._deliver(user_message_waiting=True)
            if await self._stopped():
                # The agent loop sees the stop flag next and ends the run.
                return self._deliver(user_message_waiting=False)
            remaining = None if deadline is None else deadline - loop.time()
            if remaining is not None and remaining <= 0:
                return self._deliver(user_message_waiting=False)
            step = run_state._CANCEL_CHECK_INTERVAL_SECONDS
            if remaining is not None:
                step = min(step, remaining)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), timeout=step)

    def message(self, subagent: str, text: str) -> ToolResult:
        """Send a running sub-agent a message from the main agent."""
        item = self._tracked.get(subagent)
        if item is None:
            return self._unknown_ids_error([subagent])
        if not item.running:
            return _error(
                f"{item.planned.run.title} isn't running, so it can't read "
                "messages any more."
            )
        try:
            item.channel.send_to_subagent(text)
        except MessageLimitError as error:
            return _error(str(error))
        self._emit(
            "subagent_message",
            {
                "tool_call_id": item.planned.run.tool_call_id,
                "run_id": item.planned.run.id,
                "text": text,
            },
        )
        return ToolResult(content=[{"type": "text", "text": "Sent."}])

    def _unknown_ids_error(self, run_ids: list[str]) -> ToolResult:
        known = ", ".join(
            f"{tracked.planned.run.title} ({run_id})"
            for run_id, tracked in self._tracked.items()
        )
        return _error(
            f"No sub-agent has the id {', '.join(run_ids)}. Sub-agents in this "
            f"chat: {known or 'none'}."
        )

    def _track(
        self, planned: PlannedSubagent, outcome: SubagentOutcome | None = None
    ) -> _Tracked:
        tracked = _Tracked(
            planned=planned,
            channel=MainAgentChannel(run_id=planned.run.id, notify=self._changed.set),
            outcome=outcome,
        )
        self._tracked[planned.run.id] = tracked
        return tracked

    async def stop_all(self) -> None:
        """Stop every running sub-agent. Paused ones keep their saved state,
        so a resumed chat can still continue them."""
        running = [
            item.task
            for item in self._tracked.values()
            if item.task is not None and not item.task.done()
        ]
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        if self._watcher is not None:
            self._watcher.cancel()
            await asyncio.gather(self._watcher, return_exceptions=True)

    async def end_paused(self) -> None:
        """End sub-agents paused for the user when the chat run ends for any
        other reason, since nothing will continue them."""
        reason = (
            STOPPED_BY_USER_ERROR
            if await self._stopped()
            else "The chat ended before the user answered."
        )
        for item in self._tracked.values():
            if item.paused:
                item.outcome = await self._stop_waiting(item.planned.run, reason)

    def _deliver(self, *, user_message_waiting: bool) -> ToolResult:
        messages: list[SubagentMessage] = []
        finished: list[SubagentOutcome] = []
        unfinished: list[SubagentStatusLine] = []
        for item in self._tracked.values():
            run = item.planned.run
            messages.extend(
                SubagentMessage(run_id=run.id, title=run.title, text=text)
                for text in item.channel.take_outbox()
            )
            if item.undelivered and item.outcome is not None:
                item.delivered = True
                finished.append(dataclasses.replace(item.outcome))
                # The main agent has the report now; the rest of the run
                # needn't stay in memory until the chat run ends.
                item.outcome.cited_results = []
                run.transcript = []
            elif item.running or item.paused:
                if item.channel.waiting:
                    item.channel.waiting_announced = True
                unfinished.append(
                    SubagentStatusLine(
                        run_id=run.id,
                        title=run.title,
                        status=(
                            SubagentStatus.WAITING_FOR_APPROVAL
                            if item.paused
                            else SubagentStatus.RUNNING
                        ),
                        activity=item.activity,
                        waiting_for_you=item.channel.waiting,
                    )
                )
        content = wait_result_content(
            messages, finished, unfinished, user_message_waiting=user_message_waiting
        )
        all_failed = bool(finished) and all(
            outcome.status == SubagentStatus.FAILED for outcome in finished
        )
        return ToolResult(content=list(content), is_error=all_failed and not unfinished)

    async def _pause_for_user(
        self, tool_call_id: str, paused: list[_Tracked]
    ) -> ToolResult:
        if await self._stopped():
            # Stop ends paused sub-agents too, since nothing will resume them.
            for item in paused:
                item.outcome = await self._stop_waiting(
                    item.planned.run, STOPPED_BY_USER_ERROR
                )
            return self._deliver(user_message_waiting=False)
        run_ids = [item.planned.run.id for item in paused]
        await self.deps.runs_repo.set_waiting_call(run_ids, tool_call_id)
        pending: list[ToolApproval] = []
        for run_id in run_ids:
            pending.extend(
                await self.deps.approvals_repo.list_for_run(
                    run_id, {ToolApprovalStatus.PENDING}
                )
            )
        return ToolResult(content=[], pending_approvals=pending)

    async def _user_message_waiting(self) -> bool:
        redis_client = self.deps.redis_client
        if redis_client is None:
            return False
        return await run_state.steering_queue_has_pending(
            redis_client, self.deps.chat_id
        )

    async def _stopped(self) -> bool:
        redis_client = self.deps.redis_client
        if redis_client is None:
            return False
        return await run_state.is_run_cancelled(redis_client, self.deps.chat_id)

    async def _cancel_when_stopped(self) -> None:
        while any(
            item.task is not None and not item.task.done()
            for item in self._tracked.values()
        ):
            if await self._stopped():
                for item in self._tracked.values():
                    if item.task is not None:
                        item.task.cancel()
                return
            await asyncio.sleep(run_state._CANCEL_CHECK_INTERVAL_SECONDS)

    async def _run_model(self, run: SubagentRun) -> ResolvedModel:
        enabled = {model.id for model in self.deps.enabled_models}
        if run.model_id is not None and run.model_id in enabled:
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

    async def _run_one(
        self, tracked: _Tracked, context: ToolContext
    ) -> SubagentOutcome:
        item = tracked.planned
        run = item.run

        def emit_step(step: dict[str, object]) -> None:
            if step["kind"] == "tool_call":
                tracked.activity = f"{step['tool_name']}: {step['summary']}"
            self._emit(
                "subagent_step",
                {"tool_call_id": run.tool_call_id, "run_id": run.id, **step},
            )

        outcome: SubagentOutcome | None = None
        try:
            outcome = await self._execute(tracked, context, emit_step)
        except Exception:
            logger.exception("Could not save the end of sub-agent %s", run.id)
        finally:
            # Whatever happens, the sub-agent must end with an outcome, or the
            # main agent's wait, and with it the chat run, never ends.
            if outcome is None:
                outcome = _outcome(item, SubagentStatus.FAILED, UNSAVED_ERROR)
            tracked.outcome = outcome
            self._announce(run, outcome)
        return outcome

    async def _execute(
        self, tracked: _Tracked, context: ToolContext, emit_step: StepEmitter
    ) -> SubagentOutcome:
        item = tracked.planned
        try:
            async with self._semaphore, _process_slots:
                runner = await self._build_runner(
                    item, tracked.channel, context, emit_step
                )
                return await runner.execute()
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            return await self._finish_without_running(
                item, SubagentStatus.STOPPED, STOPPED_BY_USER_ERROR
            )
        except Exception as error:
            logger.exception("Could not start sub-agent %s", item.run.id)
            return await self._finish_without_running(
                item, SubagentStatus.FAILED, f"Could not start: {error}"
            )

    def _announce(self, run: SubagentRun, outcome: SubagentOutcome) -> None:
        if outcome.status == SubagentStatus.WAITING_FOR_APPROVAL:
            self._emit(
                "subagent_waiting",
                {
                    "tool_call_id": run.tool_call_id,
                    "run_id": run.id,
                    "approval_ids": [
                        approval.id for approval in outcome.pending_approvals
                    ],
                },
            )
        else:
            self._emit(
                "subagent_finished",
                {
                    "tool_call_id": run.tool_call_id,
                    "run_id": run.id,
                    "status": outcome.status.value,
                    "error": outcome.error,
                },
            )
        self._changed.set()

    async def _build_runner(
        self,
        item: PlannedSubagent,
        channel: MainAgentChannel,
        context: ToolContext,
        emit_step: StepEmitter,
    ) -> SubagentRunner:
        deps = self.deps
        loaded: set[str] = set()
        built = await deps.build_tools(loaded)
        connector_handler = built.toolset.connector_handler
        builtin_toolsets = built.toolset.builtin_toolsets
        if item.allowed_tools is not None:
            loaded.update(
                name
                for name in item.allowed_tools
                if toolset_for_tool(builtin_toolsets, name) is not None
            )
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
                loaded_tools_from_history(
                    item.run.transcript, connector_handler, builtin_toolsets
                )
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
            channel=channel,
            pending_interventions=item.interventions,
            approval_reviewer=deps.approval_reviewer,
        )

    async def _finish_without_running(
        self, item: PlannedSubagent, status: SubagentStatus, error: str
    ) -> SubagentOutcome:
        await asyncio.shield(
            self.deps.runs_repo.finish(
                item.run.id,
                status=status,
                transcript=item.run.transcript,
                report=None,
                error=error,
                input_tokens=item.run.input_tokens,
                output_tokens=item.run.output_tokens,
            )
        )
        return _outcome(item, status, error)

    def _emit(self, event_type: str, data: dict[str, object]) -> None:
        self.progress.put_nowait(ToolProgressEvent(event_type, data))

    def _emit_started(self, item: PlannedSubagent) -> None:
        self._emit(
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


def _outcome(
    item: PlannedSubagent, status: SubagentStatus, error: str
) -> SubagentOutcome:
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
