"""Extension points for omni-ai. See README.md in this package."""

from .loader import (
    ENTRY_POINT_GROUP,
    ExtensionLoadError,
    discover_extensions,
    start_extensions,
    stop_extensions,
)
from .registry import (
    extension_router,
    extension_tool_handlers,
    extension_toolset_handlers,
)
from .types import (
    PEOPLE_TOOLSET,
    AIExtension,
    Allow,
    Deny,
    GateDecision,
    ToolCallEvent,
    ToolCallOutcome,
    ToolsetHandler,
    UsageAttribution,
    UsageEnricher,
    UsageGate,
)
from .usage import (
    GATE_TIMEOUT_SECONDS,
    UsageDeniedError,
    enforce_usage_gates,
    usage_team_id,
)

__all__ = [
    "ENTRY_POINT_GROUP",
    "GATE_TIMEOUT_SECONDS",
    "AIExtension",
    "Allow",
    "Deny",
    "ExtensionLoadError",
    "GateDecision",
    "PEOPLE_TOOLSET",
    "ToolCallEvent",
    "ToolCallOutcome",
    "ToolsetHandler",
    "UsageAttribution",
    "UsageDeniedError",
    "UsageEnricher",
    "UsageGate",
    "discover_extensions",
    "enforce_usage_gates",
    "extension_router",
    "extension_tool_handlers",
    "extension_toolset_handlers",
    "start_extensions",
    "stop_extensions",
    "usage_team_id",
]
