from __future__ import annotations

from typing import TYPE_CHECKING

from .types import AIExtension, ToolsetHandler

if TYPE_CHECKING:
    from routing.types import ModelRouter
    from state import AppState
    from tools.registry import ToolHandler

# The ledger write path has no app state to read from, so the loaded list is
# also kept here. It is the same list object stored on ``AppState.extensions``.
_active: list[AIExtension] = []


def active_extensions() -> list[AIExtension]:
    return _active


def set_active_extensions(extensions: list[AIExtension]) -> None:
    global _active
    _active = extensions


def extension_router() -> ModelRouter | None:
    """The router of the first extension, in load order, that has one."""
    return next((e.router for e in _active if e.router is not None), None)


async def extension_tool_handlers(app_state: AppState) -> list[ToolHandler]:
    handlers: list[ToolHandler] = []
    for extension in _active:
        handlers.extend(await extension.tool_handlers(app_state))
    return handlers


async def extension_toolset_handlers(app_state: AppState) -> list[ToolsetHandler]:
    handlers: list[ToolsetHandler] = []
    for extension in _active:
        handlers.extend(await extension.toolset_handlers(app_state))
    return handlers
