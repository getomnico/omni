from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from anthropic.types import MessageParam, SearchResultBlockParam
from pydantic import BaseModel, Field, field_validator

from db.tool_approvals import ToolApproval

DELEGATE_TOOL_NAME = "delegate"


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


@dataclass
class SubagentRun:
    id: str
    chat_id: str
    message_id: str | None
    tool_call_id: str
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
