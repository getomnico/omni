"""Tools for searching and reading a user's previous chat sessions."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from anthropic.types import ToolParam
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from db import ChatMessage, ChatsRepository, MessagesRepository
from db.chats import ChatScope, OneProject, OutsideOtherProjects
from datetime_utils import resolve_zone
from db.models import ChatListItem, Project
from db.projects import ProjectsRepository
from tools.project_lookup import (
    PROJECT_PROPERTY,
    find_project,
    left_out_note,
    other_project_note,
    unknown_project,
)
from tools.registry import ToolContext, ToolResult
from tools.searcher_client import (
    ChatSearchHit,
    ChatSearchRequest,
    ChatSearchScope,
    OutsideOtherProjectsScope,
    ProjectScope,
    SearcherClient,
)

logger = logging.getLogger(__name__)

_SEARCH_TOOL_NAME = "search_chats"
_LIST_TOOL_NAME = "list_chats"
_READ_TOOL_NAME = "read_chat"
_TOOL_NAMES = {_SEARCH_TOOL_NAME, _LIST_TOOL_NAME, _READ_TOOL_NAME}

_DEFAULT_SEARCH_LIMIT = 10
_MAX_SEARCH_LIMIT = 20
_DEFAULT_LIST_LIMIT = 20
_MAX_LIST_LIMIT = 50
_DEFAULT_READ_LIMIT = 20
_MAX_READ_LIMIT = 50
_MAX_MESSAGE_TEXT = 2_000
_MAX_TOOL_PREVIEW = 400
_MAX_SEARCH_SNIPPET = 240
_MAX_CHAT_TITLE = 500
_MAX_READ_OUTPUT_CHARS = 32_000
_ANCHOR_CONTEXT_MESSAGES = 2


def _parse_time_bound(value: str, zone: ZoneInfo, *, is_upper: bool) -> datetime:
    """Parse an ISO 8601 date or datetime into an absolute instant.

    A bare date covers the whole day in the user's time zone, so as an upper
    bound it means the start of the following day. A datetime without an
    offset is read in the user's time zone.
    """
    text = value.strip()
    invalid = ValueError(f"{value!r} is not an ISO 8601 date (2026-12-14) or datetime")
    if "W" in text.upper():
        raise invalid

    try:
        try:
            day = date.fromisoformat(text)
        except ValueError:
            pass
        else:
            if is_upper:
                day += timedelta(days=1)
            return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)

        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as error:
            raise invalid from error
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=zone)
        return parsed.astimezone(UTC)
    except OverflowError as error:
        raise invalid from error


class _TimeRange(BaseModel):
    since: str | None = None
    until: str | None = None
    project: str | None = None

    @field_validator("project")
    @classmethod
    def _blank_project_is_unset(cls, value: str | None) -> str | None:
        # Smaller models fill optional fields with "".
        return value.strip() or None if value is not None else None

    @field_validator("since", "until")
    @classmethod
    def _reject_blank_bounds(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Date bounds cannot be blank")
        return value

    def resolve(self, zone: ZoneInfo) -> tuple[datetime | None, datetime | None]:
        since = (
            _parse_time_bound(self.since, zone, is_upper=False)
            if self.since is not None
            else None
        )
        until = (
            _parse_time_bound(self.until, zone, is_upper=True)
            if self.until is not None
            else None
        )
        if since is not None and until is not None and since >= until:
            raise ValueError("since must be earlier than until")
        return since, until


class _SearchChatsInput(_TimeRange):
    query: str
    limit: int = Field(default=_DEFAULT_SEARCH_LIMIT, ge=1, le=_MAX_SEARCH_LIMIT)


class _ListChatsInput(_TimeRange):
    limit: int = Field(default=_DEFAULT_LIST_LIMIT, ge=1, le=_MAX_LIST_LIMIT)


class _ReadChatInput(BaseModel):
    chat_id: str = Field(min_length=1)
    message_id: str | None = None
    start_seq: int | None = Field(default=None, ge=1)
    end_seq: int | None = Field(default=None, ge=1)
    limit: int = Field(default=_DEFAULT_READ_LIMIT, ge=1, le=_MAX_READ_LIMIT)
    project: str | None = None

    @field_validator("project")
    @classmethod
    def _blank_project_is_unset(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("chat_id", "message_id")
    @classmethod
    def _reject_blank_ids(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("IDs cannot be blank")
        return value

    @model_validator(mode="after")
    def _validate_sequence_range(self) -> _ReadChatInput:
        if (
            self.start_seq is not None
            and self.end_seq is not None
            and self.start_seq > self.end_seq
        ):
            raise ValueError("start_seq must not be greater than end_seq")
        return self


_FILTER_PROPERTIES: dict[str, dict[str, str]] = {
    "since": {
        "type": "string",
        "description": (
            "Only include chats with activity on or after this ISO 8601 date "
            "(2026-12-14) or datetime. Dates are in the user's time zone."
        ),
    },
    "until": {
        "type": "string",
        "description": (
            "Only include chats with activity up to and including this ISO 8601 date "
            "(2026-12-20). A datetime is an exclusive upper bound. Dates are in the "
            "user's time zone."
        ),
    },
    "project": PROJECT_PROPERTY,
}

_SEARCH_CHATS_TOOL: ToolParam = {
    "name": _SEARCH_TOOL_NAME,
    "description": (
        "Search the current user's previous Omni chat sessions by conversation title "
        "and message content. Use this to find prior decisions, preferences, answers, "
        "or other useful context that is not in the workplace search index. Covers "
        "chats outside projects and, in a project chat, that project's; pass "
        "`project` to search one project only. Results include a chat_id that can be "
        'passed to read_chat. For questions about a period ("last week", '
        '"yesterday"), narrow the search with since/until. To see what the user '
        "worked on without a topic, use list_chats instead."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The topic, question, decision, or keywords to find in past chats.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of chats to return (default: 10, maximum: 20).",
            },
            **_FILTER_PROPERTIES,
        },
        "required": ["query"],
    },
}

_LIST_CHATS_TOOL: ToolParam = {
    "name": _LIST_TOOL_NAME,
    "description": (
        "List the current user's previous Omni chat sessions in a date range, newest "
        'first, without needing a search query. Use this for questions like "what did '
        'I work on last week", "what did we discuss yesterday" or "what have I done '
        "in this project\": work out the dates from today's date, call this with since "
        "and until, then use read_chat on the chats that matter. Covers chats outside "
        "projects and, in a project chat, that project's; pass `project` to list one "
        "project's. Each result shows the chat's title, project and last activity."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "limit": {
                "type": "integer",
                "description": "Maximum number of chats to return (default: 20, maximum: 50).",
            },
            **_FILTER_PROPERTIES,
        },
        "required": [],
    },
}

_READ_CHAT_TOOL: ToolParam = {
    "name": _READ_TOOL_NAME,
    "description": (
        "Read a user's previous chat session. Use chat_id from search_chats. "
        "The result follows one branch of the conversation through its descendant "
        "leaf and is paginated by message sequence number. Pass message_id to select "
        "a branch (especially the matching_message_id returned by search_chats), "
        "and use start_seq or "
        "end_seq for later pages. A chat of another project needs `project`."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "chat_id": {
                "type": "string",
                "description": "The chat_id returned by search_chats.",
            },
            "message_id": {
                "type": "string",
                "description": (
                    "Optional branch anchor. Use a matching_message_id from search_chats "
                    "to read the branch containing the matching message. If omitted, "
                    "the active branch is read."
                ),
            },
            "start_seq": {
                "type": "integer",
                "description": "Optional inclusive sequence number at which to start reading.",
            },
            "end_seq": {
                "type": "integer",
                "description": "Optional inclusive sequence number at which to stop reading.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of messages to return (default: 20, maximum: 50).",
            },
            "project": PROJECT_PROPERTY,
        },
        "required": ["chat_id"],
    },
}


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "…"[:limit]

    prefix_length = limit - 1
    while True:
        omitted = len(text) - prefix_length
        suffix = f"… ({omitted} more characters)"
        next_prefix_length = limit - len(suffix)
        if next_prefix_length < 0:
            return "…"
        if next_prefix_length == prefix_length:
            return f"{text[:prefix_length]}{suffix}"
        prefix_length = next_prefix_length


def _single_line(text: str) -> str:
    return " ".join(text.split())


def _compact_json(value: object, limit: int) -> str:
    serialized = json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), default=str
    )
    return _truncate(serialized, limit)


def _preview_value(value: object, limit: int = _MAX_TOOL_PREVIEW) -> str | None:
    """Extract a short readable preview without returning large tool payloads."""
    if isinstance(value, str):
        compact = _single_line(value)
        return _truncate(compact, limit) if compact else None

    if isinstance(value, list):
        fragments: list[str] = []
        for item in value:
            if isinstance(item, dict):
                block_type = item.get("type")
                if block_type == "text" and isinstance(item.get("text"), str):
                    fragments.append(item["text"])
                elif block_type == "search_result":
                    title = item.get("title")
                    nested = _preview_value(item.get("content"), limit)
                    if isinstance(title, str):
                        fragments.append(
                            title if nested is None else f"{title}: {nested}"
                        )
                    elif nested is not None:
                        fragments.append(nested)
                elif block_type == "document" and isinstance(item.get("title"), str):
                    fragments.append(f"Document: {item['title']}")
            elif isinstance(item, str):
                fragments.append(item)
        if fragments:
            return _truncate(_single_line(" ".join(fragments)), limit)

    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return _truncate(_single_line(value["text"]), limit)

    if value is None:
        return None
    return _truncate(_single_line(_compact_json(value, limit)), limit)


def _render_message_content(message: ChatMessage) -> str:
    if message.error is not None:
        error_text = message.error.get("message")
        if isinstance(error_text, str):
            return f"[error: {_truncate(_single_line(error_text), _MAX_TOOL_PREVIEW)}]"
        return "[error]"

    content: object = message.message.get("content")
    if isinstance(content, str):
        return _truncate(content, _MAX_MESSAGE_TEXT)

    if not isinstance(content, list):
        return "[no readable content]"

    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue

        block_type = block.get("type")
        if block_type == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block_type == "tool_use":
            name = block.get("name")
            call = f"[Tool call: {name if isinstance(name, str) else 'unknown'}]"
            if "input" in block:
                call += f" {_compact_json(block['input'], _MAX_TOOL_PREVIEW)}"
            parts.append(call)
        elif block_type == "tool_result":
            preview = _preview_value(block.get("content"))
            parts.append(
                "[Tool result]" if preview is None else f"[Tool result: {preview}]"
            )
        elif block_type in {"thinking", "redacted_thinking"}:
            continue
        elif block_type == "image":
            parts.append("[image attachment]")
        elif block_type == "document":
            title = block.get("title")
            parts.append(
                "[document attachment]"
                if not isinstance(title, str)
                else f"[document attachment: {title}]"
            )
        elif isinstance(block_type, str):
            parts.append(f"[{block_type} block]")

    return (
        _truncate("\n".join(parts), _MAX_MESSAGE_TEXT)
        if parts
        else "[no readable content]"
    )


def _invalid_parameters(error: ValueError) -> ToolResult:
    return ToolResult(
        content=[{"type": "text", "text": f"Invalid parameters: {error}"}],
        is_error=True,
    )


def _error(text: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": text}], is_error=True)


def _result(lines: list[str], note: str | None) -> ToolResult:
    text = "\n".join(lines if note is None else [*lines, note])
    return ToolResult(content=[{"type": "text", "text": text}])


def _scope(project: Project | None, context: ToolContext) -> ChatScope:
    if project is None:
        return OutsideOtherProjects(context.project_id)
    return OneProject(project.id)


def _search_scope(scope: ChatScope) -> ChatSearchScope:
    match scope:
        case OneProject(project_id=project_id):
            return ProjectScope(project_id=project_id)
        case OutsideOtherProjects(current_project_id=current):
            return OutsideOtherProjectsScope(current_project_id=current)


def _scope_note(
    project: Project | None, projects: list[Project], context: ToolContext
) -> str | None:
    if project is None:
        return left_out_note(projects, context.project_id)
    if project.id == context.project_id:
        return None
    return other_project_note(project.name)


class ChatHistoryToolHandler:
    """Search and read chat history belonging to the current user."""

    def __init__(
        self,
        searcher: SearcherClient,
        chats_repo: ChatsRepository | None = None,
        messages_repo: MessagesRepository | None = None,
        projects_repo: ProjectsRepository | None = None,
    ) -> None:
        self._searcher = searcher
        self._chats = chats_repo if chats_repo is not None else ChatsRepository()
        self._messages = (
            messages_repo if messages_repo is not None else MessagesRepository()
        )
        self._projects = (
            projects_repo if projects_repo is not None else ProjectsRepository()
        )

    def get_tools(self) -> list[ToolParam]:
        return [_SEARCH_CHATS_TOOL, _LIST_CHATS_TOOL, _READ_CHAT_TOOL]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in _TOOL_NAMES

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if tool_name == _SEARCH_TOOL_NAME:
            return await self._execute_search(tool_input, context)
        if tool_name == _LIST_TOOL_NAME:
            return await self._execute_list(tool_input, context)
        if tool_name == _READ_TOOL_NAME:
            return await self._execute_read(tool_input, context)
        return ToolResult(
            content=[
                {"type": "text", "text": f"Unknown chat history tool: {tool_name}"}
            ],
            is_error=True,
        )

    async def _track_projects_seen(
        self, context: ToolContext, project: Project | None, chat_ids: list[str]
    ) -> None:
        """Record on the current chat which other projects these chats hold content from.

        A chat outside a project can hold some too, if it read the project itself.
        """
        if not chat_ids:
            return
        seen = await self._chats.get_seen_project_ids(chat_ids)
        if project is not None:
            seen.add(project.id)
        if context.project_id is not None:
            seen.discard(context.project_id)
        if seen:
            await self._chats.add_seen_project_ids(context.chat_id, seen)

    async def _execute_search(
        self, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        try:
            params = _SearchChatsInput.model_validate(tool_input)
        except ValidationError as error:
            return _invalid_parameters(error)

        query = params.query.strip()
        if not query:
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": "Invalid parameters: query cannot be blank",
                    }
                ],
                is_error=True,
            )

        if context.user_id is None:
            return self._unavailable_result()

        try:
            since, until = params.resolve(resolve_zone(context.user_configuration))
        except ValueError as error:
            return _invalid_parameters(error)

        try:
            projects = await self._projects.list_for_user(context.user_id)
            project: Project | None = None
            if params.project is not None:
                project = find_project(projects, params.project)
                if project is None:
                    return _error(unknown_project(params.project, projects))
            response = await self._searcher.search_chats(
                ChatSearchRequest(
                    user_id=context.user_id,
                    query=query,
                    limit=params.limit,
                    exclude_chat_id=context.chat_id,
                    scope=_search_scope(_scope(project, context)),
                    since=since,
                    until=until,
                )
            )
            hits = response.results
            await self._track_projects_seen(
                context, project, [hit.chat_id for hit in hits]
            )
        except Exception:
            logger.exception("Chat history search failed for user %s", context.user_id)
            return ToolResult(
                content=[{"type": "text", "text": "Chat history search failed."}],
                is_error=True,
            )

        note = _scope_note(project, projects, context)
        if not hits:
            return _result(["No past chats matched the query."], note)

        lines = [f"Found {len(hits)} past chat(s) matching the query:"]
        for hit in hits:
            lines.extend(self._format_search_hit(hit))
        lines.append("Use read_chat with a chat_id to read a result.")
        return _result(lines, note)

    async def _execute_list(self, tool_input: dict, context: ToolContext) -> ToolResult:
        try:
            params = _ListChatsInput.model_validate(tool_input)
        except ValidationError as error:
            return _invalid_parameters(error)

        if context.user_id is None:
            return self._unavailable_result()

        zone = resolve_zone(context.user_configuration)
        try:
            since, until = params.resolve(zone)
        except ValueError as error:
            return _invalid_parameters(error)

        try:
            projects = await self._projects.list_for_user(context.user_id)
            project: Project | None = None
            if params.project is not None:
                project = find_project(projects, params.project)
                if project is None:
                    return _error(unknown_project(params.project, projects))
            items = await self._chats.list_recent(
                user_id=context.user_id,
                limit=params.limit,
                scope=_scope(project, context),
                since=since,
                until=until,
                exclude_chat_id=context.chat_id,
            )
            await self._track_projects_seen(
                context, project, [item.chat_id for item in items]
            )
        except Exception:
            logger.exception("Chat history listing failed for user %s", context.user_id)
            return ToolResult(
                content=[{"type": "text", "text": "Chat history listing failed."}],
                is_error=True,
            )

        note = _scope_note(project, projects, context)
        if not items:
            return _result(["No past chats in that range."], note)

        lines = [f"Found {len(items)} past chat(s), newest first:"]
        lines.extend(self._format_list_item(item, zone) for item in items)
        if len(items) == params.limit:
            lines.append(
                "The list may be cut off at the limit; narrow since/until to see older chats."
            )
        lines.append("Use read_chat with a chat_id to read a result.")
        return _result(lines, note)

    async def _execute_read(self, tool_input: dict, context: ToolContext) -> ToolResult:
        try:
            params = _ReadChatInput.model_validate(tool_input)
        except ValidationError as error:
            return _invalid_parameters(error)

        if context.user_id is None:
            return self._unavailable_result()

        try:
            chat = await self._chats.get(params.chat_id)
            if chat is None or chat.user_id != context.user_id:
                return ToolResult(
                    content=[{"type": "text", "text": "Chat not found."}],
                    is_error=True,
                )

            other_project: Project | None = None
            if chat.project_id is not None and chat.project_id != context.project_id:
                projects = await self._projects.list_for_user(context.user_id)
                other_project = find_project(projects, chat.project_id)
                if other_project is None:
                    return _error("Chat not found.")
                # A chat id can turn up anywhere, such as in a memory entry, so
                # knowing it is not enough to read another project's chat.
                if (
                    params.project is None
                    or find_project(projects, params.project) != other_project
                ):
                    name = json.dumps(other_project.name, ensure_ascii=False)
                    return _error(
                        f"That chat belongs to the project {name}. Read it only if "
                        "the user's message is about that project, by passing "
                        "`project`."
                    )

            path = await self._messages.get_active_path(
                params.chat_id, message_id=params.message_id
            )
            await self._track_projects_seen(context, other_project, [chat.id])
        except Exception:
            logger.exception(
                "Chat history read failed for chat %s and user %s",
                params.chat_id,
                context.user_id,
            )
            return ToolResult(
                content=[{"type": "text", "text": "Chat could not be read."}],
                is_error=True,
            )

        if not path:
            if params.message_id is not None:
                return ToolResult(
                    content=[
                        {
                            "type": "text",
                            "text": "Message not found in that chat branch.",
                        }
                    ],
                    is_error=True,
                )
            return ToolResult(
                content=[{"type": "text", "text": "That chat has no messages."}]
            )

        branch_start = path[0].message_seq_num
        branch_end = path[-1].message_seq_num
        anchor_index: int | None = None
        if params.message_id is not None:
            anchor_index = next(
                (
                    index
                    for index, message in enumerate(path)
                    if message.id == params.message_id
                ),
                None,
            )
            if anchor_index is None:
                return ToolResult(
                    content=[
                        {
                            "type": "text",
                            "text": "Message not found in that chat branch.",
                        }
                    ],
                    is_error=True,
                )

        if params.start_seq is not None:
            start_seq = params.start_seq
        elif anchor_index is not None:
            context_index = max(0, anchor_index - _ANCHOR_CONTEXT_MESSAGES)
            start_seq = path[context_index].message_seq_num
        else:
            start_seq = branch_start

        end_seq = params.end_seq if params.end_seq is not None else branch_end
        matching_messages = [
            message
            for message in path
            if start_seq <= message.message_seq_num <= end_seq
        ]
        page = matching_messages[: params.limit]
        anchor_id = params.message_id or path[-1].id
        title = _truncate(
            _single_line(chat.title) if chat.title else "Untitled chat",
            _MAX_CHAT_TITLE,
        )

        if not page:
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f'Chat "{_single_line(title)}" has no messages in '
                            f"sequence range {start_seq}-{end_seq}. "
                            f"Branch anchor message_id={anchor_id}."
                        ),
                    }
                ]
            )

        header_lines = [
            "<past-chat-history>",
            f'Chat: "{_single_line(title)}" (chat_id={params.chat_id})',
            f"Branch anchor message_id={anchor_id}",
            "Showing messages in the requested sequence range.",
        ]
        message_lines: list[str] = []
        included_messages: list[ChatMessage] = []
        for message in page:
            role = message.message.get("role")
            role_name = role if isinstance(role, str) else "unknown"
            rendered = _render_message_content(message)
            message_lines.append(
                f"[seq {message.message_seq_num} | {role_name} | id={message.id}]\n{rendered}"
            )
            candidate = "\n\n".join(
                [*header_lines, *message_lines, "</past-chat-history>"]
            )
            if len(candidate) > _MAX_READ_OUTPUT_CHARS and included_messages:
                message_lines.pop()
                break
            included_messages.append(message)

        def update_header() -> None:
            header_lines[3] = (
                f"Showing {len(included_messages)} of {len(matching_messages)} messages "
                f"in the requested range; branch range is {branch_start}-{branch_end}."
            )

        update_header()

        def build_continuation() -> str | None:
            next_index = len(included_messages)
            if next_index >= len(matching_messages):
                return None

            next_start_seq = matching_messages[next_index].message_seq_num
            end_clause = (
                f", end_seq={params.end_seq}" if params.end_seq is not None else ""
            )
            return (
                f"More messages are available (next_start_seq={next_start_seq}). "
                "Call read_chat with "
                f"chat_id={params.chat_id}, message_id={anchor_id}, "
                f"start_seq={next_start_seq}{end_clause}, limit={params.limit}"
                + ("." if other_project is None else f", project={other_project.id}.")
            )

        continuation: str | None
        while True:
            continuation = build_continuation()
            candidate_lines = [*header_lines, *message_lines, "</past-chat-history>"]
            if continuation is not None:
                candidate_lines.insert(-1, continuation)
            if (
                len("\n\n".join(candidate_lines)) <= _MAX_READ_OUTPUT_CHARS
                or len(message_lines) <= 1
            ):
                break
            message_lines.pop()
            included_messages.pop()
            update_header()

        output_lines = [*header_lines, *message_lines]
        if other_project is not None:
            output_lines.insert(1, other_project_note(other_project.name))
        if continuation is not None:
            output_lines.append(continuation)
        output_lines.append("</past-chat-history>")
        return ToolResult(content=[{"type": "text", "text": "\n\n".join(output_lines)}])

    @staticmethod
    def _format_list_item(item: ChatListItem, zone: ZoneInfo) -> str:
        title = _truncate(
            _single_line(item.title) if item.title else "Untitled chat",
            _MAX_CHAT_TITLE,
        )
        project = (
            f'; project="{_truncate(_single_line(item.project_name), _MAX_CHAT_TITLE)}"'
            f" (project_id={item.project_id})"
            if item.project_id is not None and item.project_name is not None
            else ""
        )
        last_activity = item.last_activity_at.astimezone(zone).strftime(
            "%Y-%m-%d %H:%M %Z"
        )
        return (
            f'- chat_id={item.chat_id}; title="{title}"{project}; '
            f"last_activity={last_activity}; messages={item.message_count}"
        )

    @staticmethod
    def _format_search_hit(hit: ChatSearchHit) -> list[str]:
        title = _truncate(
            _single_line(hit.title) if hit.title else "Untitled chat",
            _MAX_CHAT_TITLE,
        )
        lines = [
            f'- chat_id={hit.chat_id}; title="{title}"; '
            f"last_activity={hit.last_activity_at.isoformat()}; "
            f"messages={hit.message_count}; "
            f"matched_in={hit.source}"
        ]
        if hit.snippet is None:
            return lines
        snippet = _truncate(_single_line(hit.snippet.text), _MAX_SEARCH_SNIPPET)
        lines.append(f'  snippet: "{snippet}"')
        if hit.source == "message":
            lines.append(
                f"  matching_message_id={hit.snippet.message_id} "
                "(pass this as message_id to read_chat for that branch)"
            )
        return lines

    @staticmethod
    def _unavailable_result() -> ToolResult:
        return ToolResult(
            content=[
                {
                    "type": "text",
                    "text": (
                        "Chat history is not available in this session because "
                        "there is no user context."
                    ),
                }
            ]
        )
