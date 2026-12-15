"""LocalToolHandler: file tools that run in a folder on the user's desktop device.

Requests go to the device over its channel in omni-web, relayed through Redis.
The device checks every path against the folders the user granted; the
workspace never sees absolute paths.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

import redis.asyncio as aioredis
from anthropic.types import ToolParam
from pydantic import BaseModel, ConfigDict, ValidationError

from db.chat_local_folders import ChatLocalFolder
from db.local_command_runs import (
    CommandDecisionKind,
    LocalCommandRun,
    LocalCommandRunsRepository,
)
from db.tool_approvals import ToolApprovalStatus
from tools.registry import ToolContext, ToolResult

logger = logging.getLogger(__name__)

LIST_DIR = "local_list_dir"
GLOB = "local_glob"
GREP = "local_grep"
READ_FILE = "local_read_file"
EDIT_FILE = "local_edit_file"
WRITE_FILE = "local_write_file"
RUN_COMMAND = "local_run_command"

READ_TOOLS = frozenset({LIST_DIR, GLOB, GREP, READ_FILE})
EDIT_TOOLS = frozenset({EDIT_FILE, WRITE_FILE})

RESULT_TIMEOUT_SECONDS = 60
# Outlives the wait, so omni-web can still tell a late result from an unknown one.
REQUEST_TTL_MARGIN_SECONDS = 15
MAX_CONTENT_BYTES = 256 * 1024

# The desktop app's limits (desktop/src/local/command-runner.ts and service.ts).
DEFAULT_COMMAND_TIMEOUT_SECONDS = 120
MAX_COMMAND_TIMEOUT_SECONDS = 600
DEVICE_CONFIRM_SECONDS = 300
COMMAND_RESULT_MARGIN_SECONDS = 30
# After a stop, how long to wait for the device's final word on the command, so a decision the
# user already made in the app is still recorded.
STOPPED_COMMAND_RESULT_SECONDS = 5.0


# omni-web uses the same keys (web/src/lib/server/desktopChannel.ts).
def device_channel_key(device_id: str) -> str:
    return f"desktop:device:{device_id}:channel"


def device_roots_key(device_id: str) -> str:
    return f"desktop:device:{device_id}:roots"


def request_device_key(request_id: str) -> str:
    return f"desktop:request:{request_id}"


def request_result_key(request_id: str) -> str:
    return f"desktop:result:{request_id}"


class DeviceRoot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root_id: str
    label: str
    read_only: bool
    allow_commands: bool


class CommandDecision(BaseModel):
    """How the desktop app decided about a command. The app asks the user itself."""

    model_config = ConfigDict(extra="forbid")

    decision: CommandDecisionKind
    prefix: str | None
    decided_at: datetime
    exit_code: int | None


class DeviceToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    ok: bool
    content: str | None
    error: str | None
    command: CommandDecision | None


@dataclass(frozen=True)
class DeviceToolRequest:
    id: str
    chat_id: str
    tool: str
    root_id: str
    input: dict
    approval_id: str | None

    def channel_message(self) -> str:
        return json.dumps(
            {
                "type": "tool_request",
                "request": {
                    "id": self.id,
                    "chat_id": self.chat_id,
                    "tool": self.tool,
                    "root_id": self.root_id,
                    "input": self.input,
                    "approval_id": self.approval_id,
                },
            }
        )

    def cancel_message(self) -> str:
        return json.dumps({"type": "tool_cancel", "request_id": self.id})


_PATH_PROPERTY = {
    "type": "string",
    "description": 'Path relative to the folder, with "/" separators. "." is the folder itself.',
}

_TOOL_DEFINITIONS: dict[str, ToolParam] = {
    LIST_DIR: {
        "name": LIST_DIR,
        "description": "List the files and folders in a directory of the user's local folder.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {**_PATH_PROPERTY, "default": "."}},
        },
    },
    GLOB: {
        "name": GLOB,
        "description": (
            "Find files in the user's local folder whose paths match a glob pattern, "
            'such as "**/*.md". Skips files the folder\'s .gitignore excludes. '
            "Returns at most 500 paths."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Glob pattern."},
                "path": {
                    **_PATH_PROPERTY,
                    "description": "Directory to search in. Defaults to the whole folder.",
                },
            },
            "required": ["pattern"],
        },
    },
    GREP: {
        "name": GREP,
        "description": (
            "Search the text of files in the user's local folder with a regular "
            'expression. Returns at most 200 matching lines as "path:line: text".'
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regular expression."},
                "path": {
                    **_PATH_PROPERTY,
                    "description": "Directory to search in. Defaults to the whole folder.",
                },
                "glob": {
                    "type": "string",
                    "description": 'Only search files matching this glob, such as "*.py".',
                },
                "case_insensitive": {"type": "boolean", "default": False},
            },
            "required": ["pattern"],
        },
    },
    READ_FILE: {
        "name": READ_FILE,
        "description": (
            "Read a text file in the user's local folder. Returns numbered lines. "
            "Use offset and limit to read a long file in parts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _PATH_PROPERTY,
                "offset": {
                    "type": "integer",
                    "description": "First line to read, counted from 1.",
                    "default": 1,
                },
                "limit": {
                    "type": "integer",
                    "description": "Most lines to read.",
                    "default": 2000,
                },
            },
            "required": ["path"],
        },
    },
    EDIT_FILE: {
        "name": EDIT_FILE,
        "description": (
            "Edit a file in the user's local folder by replacing old_text with "
            "new_text. old_text must occur exactly once in the file, so include "
            "enough surrounding text to make it unique. Read the file first. "
            "The user may have to approve the edit."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _PATH_PROPERTY,
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    WRITE_FILE: {
        "name": WRITE_FILE,
        "description": (
            "Create a file in the user's local folder, or replace all of an "
            "existing file's content. Creates missing parent folders. Prefer "
            f"{EDIT_FILE} for changes to an existing file. The user may have to "
            "approve the write."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _PATH_PROPERTY,
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    RUN_COMMAND: {
        "name": RUN_COMMAND,
        "description": (
            "Run a shell command in the user's local folder, such as a test run or "
            "git status, with the user's shell. The folder is the working directory. "
            "There is no terminal and no input, so don't start servers, watchers or "
            "anything interactive. Returns the exit code and the output, cut to its "
            "start and end when long. The user approves each command unless they "
            "always allow it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The command to run."},
                "timeout_seconds": {
                    "type": "integer",
                    "description": (
                        "Stop the command after this many seconds. "
                        f"At most {MAX_COMMAND_TIMEOUT_SECONDS}."
                    ),
                    "default": DEFAULT_COMMAND_TIMEOUT_SECONDS,
                },
            },
            "required": ["command"],
        },
    },
}


def _error(text: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": text}], is_error=True)


def _cap_content(content: str) -> str:
    encoded = content.encode("utf-8")
    if len(encoded) <= MAX_CONTENT_BYTES:
        return content
    kept = encoded[:MAX_CONTENT_BYTES].decode("utf-8", errors="ignore")
    return (
        f"{kept}\n\n[Cut at {MAX_CONTENT_BYTES // 1024} KB. "
        "Read a smaller part to see the rest.]"
    )


def _command_timeout(tool_input: dict) -> int:
    value = tool_input.get("timeout_seconds")
    if value is None:
        return DEFAULT_COMMAND_TIMEOUT_SECONDS
    if not isinstance(value, int) or not 1 <= value <= MAX_COMMAND_TIMEOUT_SECONDS:
        raise ValueError(
            f"timeout_seconds must be a whole number from 1 to {MAX_COMMAND_TIMEOUT_SECONDS}"
        )
    return value


async def read_device_root(
    redis_client: aioredis.Redis, device_id: str, root_id: str
) -> DeviceRoot | None:
    """The root as the device last reported it, or None when the device hasn't reported it."""
    raw = await redis_client.get(device_roots_key(device_id))
    if raw is None:
        return None
    roots = [DeviceRoot.model_validate(entry) for entry in json.loads(raw)]
    return next((root for root in roots if root.root_id == root_id), None)


class LocalToolHandler:
    """Runs file tools in the chat's attached folder, on the user's device."""

    def __init__(
        self,
        *,
        folder: ChatLocalFolder,
        redis_client: aioredis.Redis,
        read_only: bool,
        allow_commands: bool,
        command_runs: LocalCommandRunsRepository,
        timeout_seconds: float = RESULT_TIMEOUT_SECONDS,
    ) -> None:
        self._folder = folder
        self._redis = redis_client
        self._read_only = read_only
        self._allow_commands = allow_commands
        self._command_runs = command_runs
        self._timeout_seconds = timeout_seconds

    @classmethod
    async def for_folder(
        cls, folder: ChatLocalFolder, redis_client: aioredis.Redis
    ) -> LocalToolHandler:
        root = await read_device_root(redis_client, folder.device_id, folder.root_id)
        # An offline device still gets the edit tools; each call then says it's offline.
        read_only = root is not None and root.read_only
        # Commands need the device's current word that the folder allows them.
        allow_commands = root is not None and root.allow_commands
        return cls(
            folder=folder,
            redis_client=redis_client,
            read_only=read_only,
            allow_commands=allow_commands,
            command_runs=LocalCommandRunsRepository(),
            timeout_seconds=RESULT_TIMEOUT_SECONDS,
        )

    @property
    def folder_label(self) -> str:
        return self._folder.root_label

    @property
    def read_only(self) -> bool:
        return self._read_only

    @property
    def allow_commands(self) -> bool:
        return self._allow_commands

    def _tool_names(self) -> frozenset[str]:
        if self._read_only:
            return READ_TOOLS
        if self._allow_commands:
            return READ_TOOLS | EDIT_TOOLS | {RUN_COMMAND}
        return READ_TOOLS | EDIT_TOOLS

    def get_tools(self) -> list[ToolParam]:
        return [
            definition
            for name, definition in _TOOL_DEFINITIONS.items()
            if name in self._tool_names()
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in self._tool_names()

    def requires_approval(self, tool_name: str) -> bool:
        # Commands are approved in the desktop app, where a compromised workspace can't answer
        # for the user; the workspace only records the app's decision.
        return tool_name in EDIT_TOOLS and self._folder.edits_approval_id is None

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if not self.can_handle(tool_name):
            return _error(f"Unknown local tool: {tool_name}")

        approval = context.approval
        approved_id = (
            approval.id
            if approval is not None and approval.status == ToolApprovalStatus.APPROVED
            else None
        )
        approval_id: str | None = None
        timeout_seconds = self._timeout_seconds
        if tool_name in EDIT_TOOLS:
            approval_id = approved_id or self._folder.edits_approval_id
            if approval_id is None:
                return _error("This change to a local file was not approved.")
        elif tool_name == RUN_COMMAND:
            try:
                command_timeout = _command_timeout(tool_input)
            except ValueError as err:
                return _error(str(err))
            # The device may ask the user first, then runs the command to its timeout.
            timeout_seconds = (
                DEVICE_CONFIRM_SECONDS + command_timeout + COMMAND_RESULT_MARGIN_SECONDS
            )

        request = DeviceToolRequest(
            id=str(uuid.uuid4()),
            chat_id=context.chat_id,
            tool=tool_name,
            root_id=self._folder.root_id,
            input=tool_input,
            approval_id=approval_id,
        )
        device_id = self._folder.device_id
        request_key = request_device_key(request.id)
        result_key = request_result_key(request.id)

        await self._redis.set(
            request_key,
            device_id,
            ex=int(timeout_seconds) + REQUEST_TTL_MARGIN_SECONDS,
        )
        answered = False
        try:
            receivers = await self._redis.publish(
                device_channel_key(device_id), request.channel_message()
            )
            if receivers == 0:
                return _error(
                    f'The desktop app that shares the folder "{self.folder_label}" '
                    "isn't connected. Ask the user to open the Omni desktop app, "
                    "then try again."
                )
            popped = await self._redis.blpop([result_key], timeout=timeout_seconds)
            answered = popped is not None
        finally:
            if not answered and tool_name == RUN_COMMAND:
                await asyncio.shield(
                    self._settle_stopped_command(request, tool_input, context)
                )
            else:
                # A result that arrives after this is turned away as unknown.
                await self._redis.delete(request_key)

        if popped is None:
            logger.warning(
                "Local tool %s timed out on device %s (chat %s)",
                tool_name,
                device_id,
                context.chat_id,
            )
            return _error(
                f"The desktop app didn't answer within {int(timeout_seconds)} "
                "seconds. It may be busy or have lost its connection."
            )

        try:
            result = DeviceToolResult.model_validate_json(popped[1])
        except ValidationError:
            logger.exception("Malformed local tool result from device %s", device_id)
            return _error("The desktop app sent a result that could not be read.")

        # Every command that ran carries the app's decision; a refused one (commands off,
        # folder gone) has none, and file tools never do.
        decision_fits = (
            result.command is not None
            if tool_name == RUN_COMMAND and result.ok
            else tool_name == RUN_COMMAND or result.command is None
        )
        if not decision_fits:
            logger.error(
                "Device %s sent a %s result with a command decision that doesn't fit",
                device_id,
                tool_name,
            )
            return _error("The desktop app sent a result that could not be read.")
        if result.command is not None:
            await self._record_command(tool_input, result.command, context)

        if not result.ok:
            if result.error is None:
                raise ValueError(
                    f"Device {device_id} sent a failed result without an error"
                )
            return _error(result.error)
        text = "Done." if result.content is None else _cap_content(result.content)
        return ToolResult(content=[{"type": "text", "text": text}])

    async def _settle_stopped_command(
        self, request: DeviceToolRequest, tool_input: dict, context: ToolContext
    ) -> None:
        """Stopped or timed out: the device ends the command, closes its question and answers."""
        device_id = self._folder.device_id
        request_key = request_device_key(request.id)
        try:
            await self._redis.publish(
                device_channel_key(device_id), request.cancel_message()
            )
            popped = await self._redis.blpop(
                [request_result_key(request.id)],
                timeout=STOPPED_COMMAND_RESULT_SECONDS,
            )
        finally:
            await self._redis.delete(request_key)
        if popped is None:
            return
        try:
            result = DeviceToolResult.model_validate_json(popped[1])
        except ValidationError:
            logger.exception("Malformed local tool result from device %s", device_id)
            return
        # None when the user hadn't answered yet, so nothing was decided.
        if result.command is not None:
            await self._record_command(tool_input, result.command, context)

    async def _record_command(
        self, tool_input: dict, decision: CommandDecision, context: ToolContext
    ) -> None:
        if context.user_id is None:
            raise ValueError("Local commands run only in a user's chat")
        command = tool_input.get("command")
        if not isinstance(command, str):
            raise ValueError("A command that ran must have its command text")
        try:
            await self._command_runs.record(
                LocalCommandRun(
                    chat_id=context.chat_id,
                    user_id=context.user_id,
                    device_id=self._folder.device_id,
                    tool_call_id=context.tool_call_id,
                    root_label=self._folder.root_label,
                    command=command,
                    decision=decision.decision,
                    prefix=decision.prefix,
                    decided_at=decision.decided_at,
                    exit_code=decision.exit_code,
                )
            )
        except Exception:
            # The command already ran; losing the record mustn't hide its output from the model.
            logger.exception(
                "Could not record local command decision for chat %s", context.chat_id
            )
