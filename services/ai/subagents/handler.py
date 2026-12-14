"""The main agent's sub-agent tools: `delegate` starts sub-agents in the
background and `wait` collects their reports."""

from __future__ import annotations

import logging

from anthropic.types import ToolParam
from pydantic import ValidationError

from config import SUBAGENT_MAX_DELEGATE_CALLS, SUBAGENT_MAX_TASKS
from db.model_providers import ModelRecord
from provider_cache import ResolvedModel
from subagents.dependencies import BuiltSubagentTools, DelegateDependencies
from subagents.models import (
    DELEGATE_TOOL_NAME,
    MESSAGE_SUBAGENT_TOOL_NAME,
    SUBAGENT_TOOL_NAMES,
    WAIT_TOOL_NAME,
    DelegateInput,
    DelegateTask,
    MessageSubagentInput,
    WaitInput,
)
from subagents.supervisor import PlannedSubagent, SubagentSupervisor
from tools import ToolContext, ToolResult

__all__ = [
    "BuiltSubagentTools",
    "DelegateDependencies",
    "DelegateToolHandler",
]

logger = logging.getLogger(__name__)

MAX_WAIT_SECONDS = 300


def _delegate_description(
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
        "Start independent tasks as sub-agents that run in the background. Each "
        "task is handled by a sub-agent with its own context and the same tools "
        "you have. Use this only for two or more independent pieces of work, such "
        "as researching each of several customers or comparing several documents. "
        "Don't use it for a single lookup or for steps that depend on each other's "
        "results.\n\n"
        "This returns as soon as the sub-agents have started. Then call wait "
        "to get their reports: it returns each time one finishes or sends you "
        "a message, so you can act on a report or start more work while the "
        "rest run. Send a running sub-agent a message with send_message, for "
        "example to answer its question or change its direction. Until every "
        "sub-agent has finished you can only use delegate, send_message and "
        "wait, and you can't give your final answer.\n\n"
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


_WAIT_DESCRIPTION = (
    "Wait for the sub-agents you started with delegate. Returns when one of "
    "them finishes, sends you a message or starts waiting for one, when the "
    "user sends a new message, or after `timeout_seconds`. List "
    "`subagent_ids` to wait only on those sub-agents; leave it out to wait on "
    "all of them. The result has every sub-agent's new messages, the reports "
    "of the ones that finished since your last call, and the state of the "
    "rest. Pass `timeout_seconds: 0` to check without waiting."
)

_MESSAGE_DESCRIPTION = (
    "Send a running sub-agent a message and carry on without waiting. It reads "
    "the message before its next step, or right away if it's waiting for you. "
    "Use it to answer a sub-agent's question, give it details it's missing, or "
    "change what it's doing."
)


class DelegateToolHandler:
    def __init__(self, deps: DelegateDependencies) -> None:
        self.deps = deps
        self.supervisor = SubagentSupervisor(deps)
        self._enabled_model_ids = {model.id for model in deps.enabled_models}

    def get_tools(self) -> list[ToolParam]:
        return [
            {
                "name": DELEGATE_TOOL_NAME,
                "description": _delegate_description(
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
            },
            {
                "name": MESSAGE_SUBAGENT_TOOL_NAME,
                "description": _MESSAGE_DESCRIPTION,
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "subagent_id": {
                            "type": "string",
                            "description": "The sub-agent's id, as delegate and wait list it.",
                        },
                        "text": {"type": "string"},
                    },
                    "required": ["subagent_id", "text"],
                },
            },
            {
                "name": WAIT_TOOL_NAME,
                "description": _WAIT_DESCRIPTION,
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "subagent_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Sub-agents to wait on. Leave it out to wait on all of them.",
                        },
                        "timeout_seconds": {
                            "type": "number",
                            "minimum": 0,
                            "maximum": MAX_WAIT_SECONDS,
                            "description": "Longest to wait, in seconds. Leave it out to wait until a sub-agent finishes.",
                        },
                    },
                },
            },
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in SUBAGENT_TOOL_NAMES

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        tool_call_id = context.tool_call_id
        if tool_call_id is None:
            raise ValueError(f"{tool_name} needs the id of its tool call")
        if tool_name == WAIT_TOOL_NAME:
            return await self._wait(tool_input, tool_call_id, context)
        if tool_name == MESSAGE_SUBAGENT_TOOL_NAME:
            try:
                parsed = MessageSubagentInput.model_validate(tool_input)
            except ValidationError as error:
                return _error(f"Invalid {tool_name} input: {error}")
            return self.supervisor.message(parsed.subagent_id.strip(), parsed.text)
        return await self._delegate(tool_input, tool_call_id, context)

    async def _wait(
        self, tool_input: dict, tool_call_id: str, context: ToolContext
    ) -> ToolResult:
        try:
            parsed = WaitInput.model_validate(tool_input)
        except ValidationError as error:
            return _error(f"Invalid {WAIT_TOOL_NAME} input: {error}")
        timeout = parsed.timeout_seconds
        if timeout is not None:
            timeout = min(timeout, MAX_WAIT_SECONDS)
        await self.supervisor.adopt(tool_call_id, context)
        subagent_ids = (
            None
            if parsed.subagent_ids is None
            else {run_id.strip() for run_id in parsed.subagent_ids}
        )
        return await self.supervisor.wait(tool_call_id, timeout, subagent_ids)

    async def _delegate(
        self, tool_input: dict, tool_call_id: str, context: ToolContext
    ) -> ToolResult:
        if await self.deps.runs_repo.list_for_call(self.deps.chat_id, tool_call_id):
            # A chat that paused on a `delegate` call before sub-agents ran in
            # the background: continue it as a wait.
            await self.supervisor.adopt(tool_call_id, context)
            return await self.supervisor.wait(tool_call_id, None)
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
            await self._plan(index, task, tool_call_id)
            for index, task in enumerate(parsed.tasks)
        ]
        self.supervisor.start(planned, context)
        lines = [f"Started {len(planned)} sub-agent(s):"]
        lines.extend(f"- {item.run.title} ({item.run.id})" for item in planned)
        lines.append("")
        lines.append("Call wait to get their reports.")
        return ToolResult(content=[{"type": "text", "text": "\n".join(lines)}])

    async def _plan(
        self, index: int, task: DelegateTask, tool_call_id: str
    ) -> PlannedSubagent:
        model = self.deps.chat_model
        if task.model is not None and task.model in self._enabled_model_ids:
            resolved = await self.deps.resolve_model(task.model)
            if resolved is not None:
                model = resolved
        # Models send an empty list to mean "no restriction"; a sub-agent with
        # no tools at all couldn't do its task.
        allowed_tools = (
            {name for name in task.tools if name not in SUBAGENT_TOOL_NAMES}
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
        return PlannedSubagent(model=model, allowed_tools=allowed_tools, run=run)


def _error(message: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": message}], is_error=True)
