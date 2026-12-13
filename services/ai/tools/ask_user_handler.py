"""AskUserHandler: lets the model ask the user a question mid-run.

The call waits as a pending tool approval, so the run pauses and resumes the
same way it does for any other approval. Answering the question resolves the
approval and stores the answer on it; the tool then returns that answer.
"""

from __future__ import annotations

import json

from anthropic.types import ToolParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from tools.registry import ToolContext, ToolResult

TOOL_NAME = "ask_user_question"

_MAX_OPTIONS = 4


class QuestionOption(BaseModel):
    model_config = ConfigDict(extra="ignore")

    label: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=300)


class AskUserQuestionInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = Field(min_length=1, max_length=500)
    options: list[QuestionOption] = Field(min_length=2, max_length=_MAX_OPTIONS)
    allow_multiple: bool = False

    @model_validator(mode="after")
    def _labels_are_unique(self) -> AskUserQuestionInput:
        labels = [option.label for option in self.options]
        if len(set(labels)) != len(labels):
            raise ValueError("option labels must be unique")
        return self


class UserAnswer(BaseModel):
    """What the user picked and/or typed. At least one is set."""

    model_config = ConfigDict(extra="forbid")

    selected: list[str] = Field(default_factory=list)
    text: str | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> UserAnswer:
        if not self.selected and not (self.text and self.text.strip()):
            raise ValueError("answer is empty")
        return self


def validate_question_input(tool_input: dict) -> str | None:
    """Return a message for the model when the input is unusable, else None."""
    try:
        AskUserQuestionInput.model_validate(tool_input)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in e.errors()
        )
        return (
            f"Invalid input for {TOOL_NAME}: {problems}. The user was not asked. "
            "Provide a question and 2-4 options with unique labels."
        )
    return None


class AskUserHandler:
    def get_tools(self) -> list[ToolParam]:
        return [
            {
                "name": TOOL_NAME,
                "description": (
                    "Ask the user a question and wait for their answer. Use it when "
                    "you cannot proceed well without a decision or a missing detail "
                    "that only the user can give, such as which of several "
                    "interpretations they meant or which option they prefer. Do not "
                    "use it for things you can find with search or work out "
                    "yourself. Ask one question per call. The user picks one of the "
                    "options you give or types their own answer, so do not add an "
                    "'Other' option. Put your recommended option first. Prefer "
                    "finishing the task with a stated assumption over asking when "
                    "the cost of a wrong guess is low."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "The question, phrased so it makes sense on its own.",
                        },
                        "options": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": _MAX_OPTIONS,
                            "description": "The suggested answers, 2 to 4.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "label": {
                                        "type": "string",
                                        "description": "Short answer, a few words.",
                                    },
                                    "description": {
                                        "type": "string",
                                        "description": "Optional one-line explanation of what choosing it means.",
                                    },
                                },
                                "required": ["label"],
                            },
                        },
                        "allow_multiple": {
                            "type": "boolean",
                            "description": "Let the user pick more than one option. Default false.",
                        },
                    },
                    "required": ["question", "options"],
                },
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == TOOL_NAME

    def requires_approval(self, tool_name: str) -> bool:
        # The pending approval is how the run waits for the user's answer.
        return True

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        approval = context.approval
        if approval is None or approval.answer is None:
            return ToolResult(
                content=[
                    {"type": "text", "text": "The user has not answered the question."}
                ],
                is_error=True,
            )
        answer = UserAnswer.model_validate(approval.answer)
        return ToolResult(
            content=[{"type": "text", "text": answer_result_text(answer)}]
        )


def answer_result_text(answer: UserAnswer) -> str:
    return json.dumps(answer.model_dump(exclude_none=True))
