"""Messages between the main agent and one of its sub-agents.

Both sides send plain text and move on. Either side can also wait: the main
agent with `wait_for_subagents`, a sub-agent with `wait_for_main_agent`.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field

from anthropic.types import MessageParam, ToolParam
from pydantic import ValidationError

from config import (
    SUBAGENT_MAX_MESSAGE_CHARS,
    SUBAGENT_MAX_MESSAGES,
    SUBAGENT_REPLY_WAIT_SECONDS,
)
from subagents.models import (
    MESSAGE_MAIN_AGENT_TOOL_NAME,
    WAIT_FOR_MAIN_AGENT_TOOL_NAME,
    MessageMainAgentInput,
    WaitInput,
)
from tools import ToolContext, ToolResult

MAX_REPLY_WAIT_SECONDS = 300
NO_MESSAGE_YET = "No message from the main agent yet. Use your best judgment."


class MessageLimitError(Exception):
    pass


@dataclass
class MainAgentChannel:
    run_id: str
    # Wakes the main agent's wait.
    notify: Callable[[], None]
    inbox: list[str] = field(default_factory=list)
    # Messages to the main agent it hasn't read yet.
    outbox: list[str] = field(default_factory=list)
    sent_by_main: int = 0
    sent_by_subagent: int = 0
    # Set while the sub-agent waits for the main agent; the main agent is
    # told once per wait.
    waiting: bool = False
    waiting_announced: bool = False
    # The sub-agent's runner moves its time limit forward by the time it
    # spent waiting, so waiting on the main agent never uses it up.
    on_waited: Callable[[float], None] | None = None
    _reply: asyncio.Future[None] | None = None

    def send_to_subagent(self, text: str) -> None:
        _check_length(text)
        if self.sent_by_main >= SUBAGENT_MAX_MESSAGES:
            raise MessageLimitError(
                f"You already sent this sub-agent {SUBAGENT_MAX_MESSAGES} "
                "messages, which is the limit."
            )
        self.sent_by_main += 1
        self.inbox.append(text)
        if self._reply is not None and not self._reply.done():
            self._reply.set_result(None)

    def send_to_main(self, text: str) -> None:
        _check_length(text)
        if self.sent_by_subagent >= SUBAGENT_MAX_MESSAGES:
            raise MessageLimitError(
                f"You already sent the main agent {SUBAGENT_MAX_MESSAGES} "
                "messages, which is the limit. Put the rest in your report."
            )
        self.sent_by_subagent += 1
        self.outbox.append(text)
        self.notify()

    def take_inbox(self) -> list[str]:
        messages, self.inbox = self.inbox, []
        return messages

    def take_outbox(self) -> list[str]:
        messages, self.outbox = self.outbox, []
        return messages

    def inbox_messages(self) -> list[MessageParam]:
        """Messages from the main agent, as the sub-agent's loop adds them to
        its conversation between steps."""
        return [
            {"role": "user", "content": f"Message from the main agent:\n\n{text}"}
            for text in self.take_inbox()
        ]

    async def wait_for_main(self, timeout_seconds: float) -> list[str]:
        if self.inbox:
            return self.take_inbox()
        loop = asyncio.get_running_loop()
        self._reply = loop.create_future()
        self.waiting = True
        self.waiting_announced = False
        self.notify()
        started = loop.time()
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._reply), timeout_seconds)
        finally:
            self.waiting = False
            self._reply = None
            if self.on_waited is not None:
                self.on_waited(loop.time() - started)
        return self.take_inbox()


def _check_length(text: str) -> None:
    if len(text) > SUBAGENT_MAX_MESSAGE_CHARS:
        raise MessageLimitError(
            f"Messages can be at most {SUBAGENT_MAX_MESSAGE_CHARS} characters; "
            f"this one has {len(text)}."
        )


class MainAgentToolHandler:
    """A sub-agent's tools for talking to the main agent."""

    def __init__(self, channel: MainAgentChannel) -> None:
        self.channel = channel

    def get_tools(self) -> list[ToolParam]:
        return [
            {
                "name": MESSAGE_MAIN_AGENT_TOOL_NAME,
                "description": (
                    "Send the main agent that gave you this task a message, and "
                    "carry on. Use it to ask a question you can't answer on your "
                    "own, to flag a problem, or to share a finding that could "
                    "change its plans. Your final report still goes back on its "
                    "own, so don't send your results here. If you need an answer "
                    f"before you go on, call {WAIT_FOR_MAIN_AGENT_TOOL_NAME} next."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
            {
                "name": WAIT_FOR_MAIN_AGENT_TOOL_NAME,
                "description": (
                    "Wait for a message from the main agent, then return it. "
                    "Messages also reach you between your steps without waiting, "
                    "so only wait when you can't go on without an answer."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "timeout_seconds": {
                            "type": "number",
                            "minimum": 0,
                            "maximum": MAX_REPLY_WAIT_SECONDS,
                            "description": f"Longest to wait. Defaults to {SUBAGENT_REPLY_WAIT_SECONDS}.",
                        }
                    },
                },
            },
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in (
            MESSAGE_MAIN_AGENT_TOOL_NAME,
            WAIT_FOR_MAIN_AGENT_TOOL_NAME,
        )

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        try:
            if tool_name == MESSAGE_MAIN_AGENT_TOOL_NAME:
                parsed = MessageMainAgentInput.model_validate(tool_input)
                self.channel.send_to_main(parsed.text)
                return _text("Sent.")
            wait = WaitInput.model_validate(tool_input)
        except ValidationError as error:
            return _text(f"Invalid {tool_name} input: {error}", is_error=True)
        except MessageLimitError as error:
            return _text(str(error), is_error=True)
        timeout = (
            SUBAGENT_REPLY_WAIT_SECONDS
            if wait.timeout_seconds is None
            else min(wait.timeout_seconds, MAX_REPLY_WAIT_SECONDS)
        )
        messages = await self.channel.wait_for_main(timeout)
        if not messages:
            return _text(NO_MESSAGE_YET)
        return _text(
            "\n\n".join(f"Message from the main agent:\n\n{text}" for text in messages)
        )


def _text(text: str, *, is_error: bool = False) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": text}], is_error=is_error)
