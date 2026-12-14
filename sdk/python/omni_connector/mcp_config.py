"""Lightweight MCP server configuration shared by MCP and non-MCP connectors."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

MCP_AUTH_STATUS_FILE_ENV = "OMNI_MCP_AUTH_STATUS_FILE"
MCP_AUTH_REQUIRED_MESSAGE = "MCP authentication required"


@dataclass(frozen=True)
class StdioMcpServer:
    """Configuration for an MCP server reached via stdio (subprocess)."""

    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None
    cwd: str | None = None


@dataclass(frozen=True)
class HttpMcpServer:
    """Configuration for a remote MCP server reached via Streamable HTTP."""

    url: str
    headers: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = 30.0
    sse_read_timeout_seconds: float = 300.0


McpServer = StdioMcpServer | HttpMcpServer


McpToolMode = Literal["read", "write"]


@dataclass(frozen=True)
class McpToolPolicy:
    """Which MCP tools a connector exposes, and with which mode.

    A tool that is not exposed is left out of the manifest and cannot be
    dispatched. Tools the server marks ``destructiveHint=true`` are left out
    unless named in ``allowed_tools`` or ``allowed_destructive_tools``.
    Tools without ``readOnlyHint=true`` are write tools (they need approval)
    unless ``mode_overrides`` says otherwise, for vendors that mark tools
    wrong.
    """

    allowed_tools: frozenset[str] | None = None
    """When set, only these tools are exposed."""
    hidden_tools: frozenset[str] = frozenset()
    allowed_destructive_tools: frozenset[str] = frozenset()
    mode_overrides: Mapping[str, McpToolMode] = field(default_factory=dict)

    def tool_mode(
        self,
        name: str,
        *,
        read_only_hint: bool | None,
        destructive_hint: bool | None,
    ) -> McpToolMode | None:
        """Return the tool's mode, or None when the tool is not exposed."""
        if name in self.hidden_tools:
            return None
        if self.allowed_tools is not None and name not in self.allowed_tools:
            return None
        read_only = read_only_hint is True
        explicitly_allowed = name in self.allowed_destructive_tools or (
            self.allowed_tools is not None and name in self.allowed_tools
        )
        if destructive_hint is True and not read_only and not explicitly_allowed:
            return None
        override = self.mode_overrides.get(name)
        if override is not None:
            return override
        return "read" if read_only else "write"
