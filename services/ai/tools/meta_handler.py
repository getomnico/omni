"""MetaToolHandler: discover and load connector tools and built-in toolsets on
demand.

Connector tools are no longer dumped into the LLM context up front. Instead, the
system prompt advertises *toolsets* (one entry per source, plus built-in toolsets
such as `people`), tool_search discovers candidate tools, and the model
explicitly loads tools via load_tool or load_tool_set. See issue #203.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from typing import cast
from collections.abc import Awaitable, Callable, Mapping, Sequence

from anthropic.types import (
    MessageParam,
    ToolParam,
    ToolResultBlockParam,
    ToolUseBlockParam,
)

from tools.connector_handler import ConnectorAction, ConnectorToolHandler
from tools.registry import ToolContext, ToolResult
from tools.searcher_client import (
    CapabilitiesSyncRequest,
    CapabilitySearchRequest,
    CapabilityUpsert,
    SearcherClient,
)
from tools.toolsets import Toolset, toolset_for_tool

logger = logging.getLogger(__name__)

_TOOL_NAMES = {"tool_search", "load_tool", "load_tool_set"}
# The meta-tools whose job is to load connector and built-in tools into a session.
LOADER_TOOL_NAMES = frozenset({"load_tool", "load_tool_set"})
_DEFAULT_LIMIT = 10
_MAX_LIMIT = 25
_TOKEN_RE = re.compile(r"[a-z0-9]+")
OnLoad = Callable[[set[str]], Awaitable[None]]


def exact_tool_names_for_query(
    query: str, actions: Mapping[str, ConnectorAction]
) -> set[str]:
    """Return a unique exact action or every tool for an exact source query."""
    query_tokens = set(_TOKEN_RE.findall(query.lower()))
    if not query_tokens:
        return set()

    exact_action_matches = {
        tool_name
        for tool_name, action in actions.items()
        if query_tokens
        in (
            set(_TOKEN_RE.findall(tool_name.lower())),
            set(_TOKEN_RE.findall(action.action_name.lower())),
        )
    }
    if len(exact_action_matches) == 1:
        return exact_action_matches

    return {
        tool_name
        for tool_name, action in actions.items()
        if query_tokens
        in (
            set(_TOKEN_RE.findall(action.source_type.lower())),
            set(_TOKEN_RE.findall(action.source_name.lower())),
        )
    }


def exact_toolset_tool_names_for_query(
    query: str, toolsets: Sequence[Toolset]
) -> set[str]:
    """Every tool of the built-in toolset the query names exactly."""
    query_tokens = set(_TOKEN_RE.findall(query.lower()))
    for toolset in toolsets:
        if query_tokens == {toolset.name}:
            return toolset.tool_names()
    return set()


class MetaToolHandler:
    """Meta-tools that let the LLM discover and load connector tools and
    built-in toolsets on demand."""

    _publish_lock = asyncio.Lock()
    _published_capability_keys: set[tuple[int, str]] = set()

    def __init__(
        self,
        connector_handler: ConnectorToolHandler,
        loaded: set[str],
        on_load: OnLoad,
        searcher_client: SearcherClient | None = None,
        toolsets: Sequence[Toolset] = (),
    ) -> None:
        self._ch = connector_handler
        self._loaded = loaded
        self._on_load = on_load
        self._searcher_client = searcher_client
        self.toolsets = list(toolsets)

    def get_tools(self) -> list[ToolParam]:
        return [
            ToolParam(
                name="tool_search",
                description=(
                    "Search across loadable tools (connector tools and built-in "
                    "toolsets) by keyword. Returns matching tool names and "
                    "descriptions; use load_tool to make chosen tools callable on "
                    "your next turn."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Keywords matched against tool name and description.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": (
                                f"Max tools to return (default {_DEFAULT_LIMIT}, "
                                f"max {_MAX_LIMIT})."
                            ),
                            "default": _DEFAULT_LIMIT,
                            "maximum": _MAX_LIMIT,
                            "minimum": 1,
                        },
                    },
                    "required": ["query"],
                },
            ),
            ToolParam(
                name="load_tool",
                description=(
                    "Load one exact tool by tool name. Use tool_search first to find "
                    "tool names. Loaded tools become callable on your next turn."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "tool_name": {
                            "type": "string",
                            "description": "Exact tool name returned by tool_search.",
                        }
                    },
                    "required": ["tool_name"],
                },
            ),
            ToolParam(
                name="load_tool_set",
                description=(
                    "Load a whole toolset into this conversation. Provide toolset (a "
                    "built-in toolset, e.g. 'people'), source_id (a specific connector "
                    "source) or source_type (all connector sources of that type, e.g. "
                    "'gmail'). Loaded tools become callable on your next turn."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "toolset": {
                            "type": "string",
                            "description": "Built-in toolset to load: "
                            + ", ".join(t.name for t in self.toolsets)
                            + ".",
                        },
                        "source_id": {
                            "type": "string",
                            "description": "Specific source id to load.",
                        },
                        "source_type": {
                            "type": "string",
                            "description": "Source type to load (loads all sources of this type).",
                        },
                    },
                },
            ),
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in _TOOL_NAMES

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if tool_name == "tool_search":
            return await self._tool_search(tool_input)
        if tool_name == "load_tool":
            return await self._load_tool(tool_input)
        if tool_name == "load_tool_set":
            return await self._load_tool_set(tool_input)
        return ToolResult(
            content=[{"type": "text", "text": f"Unknown meta-tool: {tool_name}"}],
            is_error=True,
        )

    async def _tool_search(self, tool_input: dict) -> ToolResult:
        query = (tool_input.get("query") or "").strip()
        if not query:
            return ToolResult(
                content=[{"type": "text", "text": "Missing required parameter: query"}],
                is_error=True,
            )

        raw_limit = tool_input.get("limit", _DEFAULT_LIMIT)
        try:
            limit = max(1, min(int(raw_limit), _MAX_LIMIT))
        except (TypeError, ValueError):
            limit = _DEFAULT_LIMIT

        query_tokens = set(_TOKEN_RE.findall(query.lower()))
        if not query_tokens:
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": f"No searchable tokens in query: {query!r}",
                    }
                ],
                is_error=True,
            )

        builtin = [
            (tool["name"], toolset)
            for toolset in self.toolsets
            if toolset.matches(query_tokens)
            for tool in toolset.get_tools()
        ]
        matches = (
            await self._search_tool_capabilities(query, limit)
            if self._ch.actions
            else []
        )

        if not matches and not builtin:
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"No tools matched {query!r}. Try `load_tool_set` with a "
                            "specific source_type from the toolsets list, or rephrase."
                        ),
                    }
                ],
            )

        lines = [f"Found {len(matches) + len(builtin)} tool(s) matching {query!r}:"]
        for tool_name, toolset in builtin:
            lines.append(f"- {tool_name} — in the {toolset.name} toolset")
        for tool_name, action in matches:
            desc = (
                (action.description or "").strip().splitlines()[0]
                if action.description
                else ""
            )
            lines.append(f"- {tool_name} — {desc}")

        exact_tool_names = exact_tool_names_for_query(
            query, self._ch.actions
        ) or exact_toolset_tool_names_for_query(query, self.toolsets)
        if exact_tool_names:
            newly_loaded = await self._mark_loaded(exact_tool_names)
            tool_label = (
                next(iter(exact_tool_names))
                if len(exact_tool_names) == 1
                else f"{len(exact_tool_names)} matching source tools"
            )
            if newly_loaded:
                lines.append(
                    f"Exact match loaded and now callable: {tool_label}. "
                    "Call it on your next turn."
                )
            else:
                lines.append(f"Exact match already loaded and callable: {tool_label}.")
        else:
            lines.append(
                "Call load_tool with the exact tool name for any tools you need."
            )

        return ToolResult(content=[{"type": "text", "text": "\n".join(lines)}])

    async def _search_tool_capabilities(
        self, query: str, limit: int
    ) -> list[tuple[str, ConnectorAction]]:
        if self._searcher_client is None:
            raise RuntimeError("tool_search requires a searcher client")

        response = await self._searcher_client.search_capabilities(
            CapabilitySearchRequest(
                capability_type="tool",
                query=query,
                limit=limit,
                allowed_ids=[f"tool:{tool_name}" for tool_name in self._ch.actions],
            )
        )
        matches: list[tuple[str, ConnectorAction]] = []
        seen: set[str] = set()
        for result in response.results:
            tool_name = result.data["tool_name"]
            action = self._ch.actions.get(tool_name)
            if action is None or tool_name in seen:
                continue
            seen.add(tool_name)
            matches.append((tool_name, action))
        return matches

    async def publish_tool_capabilities(self) -> None:
        if self._searcher_client is None or not self._ch.actions:
            return

        capabilities = self._tool_capabilities()
        publish_key = (
            id(self._searcher_client),
            self._capability_fingerprint(capabilities),
        )
        if publish_key in self._published_capability_keys:
            return

        async with self._publish_lock:
            if publish_key in self._published_capability_keys:
                return
            try:
                grouped: dict[str, list[CapabilityUpsert]] = {}
                for capability in capabilities:
                    if not capability.source_id:
                        continue
                    grouped.setdefault(capability.source_id, []).append(capability)
                for publisher_id, group in grouped.items():
                    await self._searcher_client.sync_capabilities(
                        CapabilitiesSyncRequest(
                            publisher_id=publisher_id,
                            capability_type="tool",
                            capabilities=group,
                        )
                    )
            except Exception as e:
                logger.warning(f"Failed to publish connector tool capabilities: {e}")
                return
            self._published_capability_keys.add(publish_key)

    def _tool_capabilities(self) -> list[CapabilityUpsert]:
        capabilities: list[CapabilityUpsert] = []
        for tool_name, action in self._ch.actions.items():
            capabilities.append(
                CapabilityUpsert(
                    id=f"tool:{tool_name}",
                    capability_type="tool",
                    name=tool_name,
                    description=action.description or "",
                    publisher_id=action.source_id,
                    source_id=action.source_id,
                    source_type=action.source_type,
                    search_text=(
                        f"{tool_name} {action.source_type} {action.source_name} "
                        f"{action.action_name} {action.description or ''}"
                    ),
                    data={
                        "tool_name": tool_name,
                        "description": action.description or "",
                        "source_id": action.source_id,
                        "source_type": action.source_type,
                        "source_name": action.source_name,
                        "action_name": action.action_name,
                        "mode": action.mode,
                    },
                )
            )
        return capabilities

    def _capability_fingerprint(self, capabilities: list[CapabilityUpsert]) -> str:
        payload = [capability.model_dump() for capability in capabilities]
        payload.sort(key=lambda capability: capability["id"])
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def _load_tool(self, tool_input: dict) -> ToolResult:
        tool_name = (tool_input.get("tool_name") or "").strip()
        if not tool_name:
            return ToolResult(
                content=[
                    {"type": "text", "text": "Missing required parameter: tool_name"}
                ],
                is_error=True,
            )

        action = self._ch.actions.get(tool_name)
        toolset = toolset_for_tool(self.toolsets, tool_name)
        if action is None and toolset is None:
            return ToolResult(
                content=[{"type": "text", "text": f"Unknown tool: {tool_name}"}],
                is_error=True,
            )

        newly_loaded = await self._mark_loaded({tool_name})
        desc = (
            (action.description or "").strip().splitlines()[0]
            if action is not None and action.description
            else ""
        )
        lines = [f"Loaded tool: {tool_name}"]
        if desc:
            lines.append(f"- {desc}")
        if not newly_loaded:
            lines.append("(Tool was already loaded.)")
        lines.append("Call this tool on your next turn.")
        return ToolResult(content=[{"type": "text", "text": "\n".join(lines)}])

    async def _load_tool_set(self, tool_input: dict) -> ToolResult:
        toolset_name = tool_input.get("toolset")
        source_id = tool_input.get("source_id")
        source_type = tool_input.get("source_type")

        if toolset_name:
            return await self._load_builtin_toolset(toolset_name)

        if not source_id and not source_type:
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": "Provide toolset, source_id or source_type.",
                    }
                ],
                is_error=True,
            )

        target_ids: set[str] = set()
        matched_tools: dict[str, ConnectorAction] = {}
        for tool_name, action in self._ch.actions.items():
            if (source_id and action.source_id == source_id) or (
                source_type and action.source_type == source_type
            ):
                target_ids.add(action.source_id)
                matched_tools[tool_name] = action

        if not target_ids:
            key = source_id or source_type
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"No connector toolset found for {key!r}. "
                            "Use the toolsets list in the system prompt to find "
                            "a valid source_type."
                        ),
                    }
                ],
                is_error=True,
            )

        newly_loaded = await self._mark_loaded(set(matched_tools))

        lines = [
            f"Loaded {len(matched_tools)} tool(s) from " f"{len(target_ids)} source(s):"
        ]
        for tool_name, action in sorted(matched_tools.items()):
            desc = (
                (action.description or "").strip().splitlines()[0]
                if action.description
                else ""
            )
            lines.append(f"- {tool_name} — {desc}")
        if not newly_loaded:
            lines.append("(All targeted tools were already loaded.)")
        lines.append("Call any of these tools on your next turn.")

        return ToolResult(content=[{"type": "text", "text": "\n".join(lines)}])

    async def _load_builtin_toolset(self, name: str) -> ToolResult:
        toolset = next((t for t in self.toolsets if t.name == name), None)
        if toolset is None:
            known = ", ".join(t.name for t in self.toolsets) or "none"
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": f"No toolset named {name!r}. Built-in toolsets: {known}.",
                    }
                ],
                is_error=True,
            )
        tool_names = toolset.tool_names()
        newly_loaded = await self._mark_loaded(tool_names)
        lines = [f"Loaded the {toolset.name} toolset: {', '.join(sorted(tool_names))}."]
        if not newly_loaded:
            lines.append("(All of its tools were already loaded.)")
        lines.append("Call any of these tools on your next turn.")
        return ToolResult(content=[{"type": "text", "text": "\n".join(lines)}])

    async def _mark_loaded(self, tool_names: set[str]) -> set[str]:
        """Add tool names to the loaded set; persist if the set changed."""
        newly = tool_names - self._loaded
        if not newly:
            return set()
        self._loaded |= newly
        try:
            await self._on_load(newly)
        except Exception as e:
            logger.warning(f"Failed to persist loaded toolsets {newly}: {e}")
        return newly


def loaded_tools_from_history(
    messages: list[MessageParam],
    connector_handler: ConnectorToolHandler,
    toolsets: Sequence[Toolset] = (),
) -> set[str]:
    """The tools that successful loader calls in `messages` loaded, so a
    resumed conversation can offer them again."""
    tool_calls: dict[str, ToolUseBlockParam] = {}
    loaded: set[str] = set()

    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            continue
        for block in content:
            match block["type"]:
                case "tool_use":
                    tool_use = cast(ToolUseBlockParam, block)
                    tool_calls[tool_use["id"]] = tool_use
                case "tool_result":
                    tool_result = cast(ToolResultBlockParam, block)
                    if tool_result.get("is_error", False):
                        continue
                    call = tool_calls.get(tool_result["tool_use_id"])
                    if call is None:
                        continue
                    loaded.update(
                        _loaded_tools_from_meta_call(
                            call["name"], call["input"], connector_handler, toolsets
                        )
                    )
                case _:
                    continue

    return loaded


def _loaded_tools_from_meta_call(
    tool_name: str,
    tool_input: dict[str, object],
    connector_handler: ConnectorToolHandler,
    toolsets: Sequence[Toolset],
) -> set[str]:
    if tool_name == "tool_search":
        query = tool_input.get("query")
        if isinstance(query, str):
            return exact_tool_names_for_query(
                query, connector_handler.actions
            ) or exact_toolset_tool_names_for_query(query, toolsets)
    if tool_name == "load_tool":
        requested = tool_input.get("tool_name")
        if isinstance(requested, str) and (
            requested in connector_handler.actions
            or toolset_for_tool(toolsets, requested) is not None
        ):
            return {requested}
    if tool_name == "load_tool_set":
        toolset_name = tool_input.get("toolset")
        if isinstance(toolset_name, str) and toolset_name:
            toolset = next((t for t in toolsets if t.name == toolset_name), None)
            return set() if toolset is None else toolset.tool_names()
        source_id = tool_input.get("source_id")
        if isinstance(source_id, str) and source_id:
            return {
                name
                for name, action in connector_handler.actions.items()
                if action.source_id == source_id
            }
        source_type = tool_input.get("source_type")
        if isinstance(source_type, str) and source_type:
            return {
                name
                for name, action in connector_handler.actions.items()
                if action.source_type == source_type
            }
    return set()
