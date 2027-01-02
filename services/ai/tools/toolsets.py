"""Built-in toolsets: groups of built-in tools that stay out of the model's tool
list until it loads them with `load_tool_set(toolset=...)` or `load_tool`, the
way connector tools do. This keeps tools that most chats never need from
costing tokens on every turn."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from anthropic.types import ToolParam

from extensions import PEOPLE_TOOLSET, extension_toolset_handlers
from memory import MemoryProvider
from scheduled_tasks.service import ScheduledTaskService
from tools.change_setting_handler import ChangeSettingHandler
from tools.memory_handler import DELETE_MEMORY, SEARCH_MEMORY, MemoryToolHandler
from tools.people_handler import PeopleSearchHandler
from tools.registry import ToolContext, ToolHandler, ToolResult
from tools.scheduled_task_handler import ScheduledTaskToolHandler
from tools.settings_handler import SettingsToolHandler

if TYPE_CHECKING:
    from state import AppState

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass
class Toolset:
    """A named group of tool handlers that the model loads on demand. It
    dispatches calls like any handler; `build_turn_tools` offers only the
    tools that have been loaded."""

    name: str
    summary: str
    # Words that make `tool_search` point at this toolset.
    keywords: frozenset[str]
    handlers: list[ToolHandler] = field(default_factory=list)

    def get_tools(self) -> list[ToolParam]:
        return [tool for handler in self.handlers for tool in handler.get_tools()]

    def tool_names(self) -> set[str]:
        return {tool["name"] for tool in self.get_tools()}

    def loaded_tools(self, loaded_tool_names: set[str]) -> list[ToolParam]:
        return [t for t in self.get_tools() if t["name"] in loaded_tool_names]

    def matches(self, query_tokens: set[str]) -> bool:
        own = set(self.keywords) | {self.name}
        for name in self.tool_names():
            own |= set(_TOKEN_RE.findall(name.lower()))
        return not query_tokens.isdisjoint(own)

    def can_handle(self, tool_name: str) -> bool:
        return any(h.can_handle(tool_name) for h in self.handlers)

    def requires_approval(self, tool_name: str) -> bool:
        return self._handler_for(tool_name).requires_approval(tool_name)

    async def input_problem(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> str | None:
        check = getattr(self._handler_for(tool_name), "input_problem", None)
        return await check(tool_name, tool_input, context) if check else None

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        return await self._handler_for(tool_name).execute(
            tool_name, tool_input, context
        )

    def _handler_for(self, tool_name: str) -> ToolHandler:
        for handler in self.handlers:
            if handler.can_handle(tool_name):
                return handler
        raise KeyError(f"No handler in toolset {self.name!r} for {tool_name!r}")


def people_toolset(handlers: list[ToolHandler]) -> Toolset:
    return Toolset(
        name=PEOPLE_TOOLSET,
        summary=(
            "the people directory: find people and their title, manager, "
            "department, email or office"
        ),
        keywords=frozenset(
            {
                "person",
                "people",
                "directory",
                "employee",
                "employees",
                "manager",
                "reports",
                "org",
                "team",
                "colleague",
            }
        ),
        handlers=handlers,
    )


MEMORY_TOOLSET = "memory"


def memory_toolset(provider: MemoryProvider, *, read_only: bool = False) -> Toolset:
    return Toolset(
        name=MEMORY_TOOLSET,
        summary="what is remembered about the user: search it or delete entries",
        keywords=frozenset(
            {
                "memories",
                "remember",
                "remembered",
                "recall",
                "forget",
                "note",
                "notes",
            }
        ),
        handlers=[
            MemoryToolHandler(
                provider,
                [SEARCH_MEMORY] if read_only else [SEARCH_MEMORY, DELETE_MEMORY],
            )
        ],
    )


SCHEDULED_TASKS_TOOLSET = "scheduled_tasks"


def scheduled_tasks_toolset(
    service: ScheduledTaskService, *, can_email: bool
) -> Toolset:
    return Toolset(
        name=SCHEDULED_TASKS_TOOLSET,
        summary=(
            "tasks you do for the user at set times: list, create, change, pause, "
            "resume, run or delete them"
        ),
        keywords=frozenset(
            {
                "schedule",
                "scheduled",
                "recurring",
                "remind",
                "reminder",
                "daily",
                "weekly",
                "monthly",
                "cron",
            }
        ),
        handlers=[ScheduledTaskToolHandler(service, can_email=can_email)],
    )


SETTINGS_TOOLSET = "settings"


def settings_toolset(
    *, is_admin: bool, running_source_types: Collection[str] | None
) -> Toolset:
    return Toolset(
        name=SETTINGS_TOOLSET,
        summary=(
            "Omni's own settings, and the sync history of connected apps: read them, "
            "change a few of them, and find out why an app isn't syncing"
        ),
        keywords=frozenset(
            {
                "setting",
                "configure",
                "configuration",
                "sync",
                "syncing",
                "synced",
                "source",
                "sources",
                "connector",
                "connection",
                "connections",
                "timezone",
                "pause",
                "resume",
            }
        ),
        handlers=[
            SettingsToolHandler(
                is_admin=is_admin, running_source_types=running_source_types
            ),
            ChangeSettingHandler(is_admin=is_admin),
        ],
    )


async def build_builtin_toolsets(app_state: AppState) -> list[Toolset]:
    """Core's built-in toolsets, with the tools extensions add to them."""
    people = people_toolset(
        [PeopleSearchHandler(searcher_tool=app_state.searcher_tool)]
    )
    toolsets = {people.name: people}
    for contributed in await extension_toolset_handlers(app_state):
        toolset = toolsets.get(contributed.toolset)
        if toolset is None:
            raise ValueError(
                f"An extension added tools to unknown toolset {contributed.toolset!r}"
            )
        toolset.handlers.append(contributed.handler)
    return list(toolsets.values())


def toolset_for_tool(toolsets: Sequence[Toolset], tool_name: str) -> Toolset | None:
    return next((t for t in toolsets if tool_name in t.tool_names()), None)
