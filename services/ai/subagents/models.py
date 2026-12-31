from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from anthropic.types import MessageParam, SearchResultBlockParam
from pydantic import BaseModel, Field, field_validator

from db.tool_approvals import ToolApproval

# Both sides talk with the same two verbs, `send_message` and `wait`; only
# the main agent says which sub-agent it means.
DELEGATE_TOOL_NAME = "delegate"
WAIT_TOOL_NAME = "wait"
MESSAGE_SUBAGENT_TOOL_NAME = "send_message"
# The only tools the main agent may use while any sub-agent is live.
SUBAGENT_TOOL_NAMES = frozenset(
    {DELEGATE_TOOL_NAME, WAIT_TOOL_NAME, MESSAGE_SUBAGENT_TOOL_NAME}
)

# A sub-agent's side of the conversation with the main agent.
MESSAGE_MAIN_AGENT_TOOL_NAME = "send_message"
WAIT_FOR_MAIN_AGENT_TOOL_NAME = "wait"
MAIN_AGENT_TOOL_NAMES = frozenset(
    {MESSAGE_MAIN_AGENT_TOOL_NAME, WAIT_FOR_MAIN_AGENT_TOOL_NAME}
)


class SubagentStatus(StrEnum):
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    STOPPED = "stopped"


class DelegateTask(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    instructions: str = Field(min_length=1)
    model: str | None = None
    tools: list[str] | None = None

    @field_validator("title", "instructions")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class DelegateInput(BaseModel):
    tasks: list[DelegateTask] = Field(min_length=1)


class WaitInput(BaseModel):
    # Leave out to wait on every running sub-agent.
    subagent_ids: list[str] | None = None
    timeout_seconds: float | None = Field(default=None, ge=0)


class ReplyWaitInput(BaseModel):
    timeout_seconds: float | None = Field(default=None, ge=0)


class MessageSubagentInput(BaseModel):
    subagent_id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class MessageMainAgentInput(BaseModel):
    text: str = Field(min_length=1)


@dataclass
class SubagentRun:
    id: str
    chat_id: str
    message_id: str | None
    tool_call_id: str
    # The `wait` call that ended the chat run while this run
    # waited for the user. Resuming the chat runs that call again.
    waiting_tool_call_id: str | None
    task_index: int
    title: str
    instructions: str
    model_id: str | None
    model_name: str | None
    allowed_tools: list[str] | None
    status: SubagentStatus
    transcript: list[MessageParam]
    report: str | None
    error: str | None
    input_tokens: int
    output_tokens: int
    started_at: datetime
    finished_at: datetime | None


@dataclass
class SubagentOutcome:
    """What a finished sub-agent hands back to the `delegate` tool."""

    run_id: str
    title: str
    model_name: str
    status: SubagentStatus
    report: str | None
    error: str | None
    cited_results: list[SearchResultBlockParam]
    # What a paused sub-agent waits on; empty once it has ended.
    pending_approvals: list[ToolApproval]
