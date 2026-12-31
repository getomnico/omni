"""Tells extensions about finished tool calls through ``AIExtension.on_tool_call``."""

from __future__ import annotations

import asyncio
import logging

from .registry import active_extensions
from .types import AIExtension, ToolCallEvent

logger = logging.getLogger(__name__)

# How long a tool call waits for the hooks before leaving them to finish alone.
HOOK_WAIT_SECONDS = 2.0
SHUTDOWN_WAIT_SECONDS = 5.0

# The event loop only holds weak references to tasks.
_tasks: set[asyncio.Task[None]] = set()


def tool_call_listeners() -> list[AIExtension]:
    """The loaded extensions that override ``on_tool_call``."""
    return [
        extension
        for extension in active_extensions()
        if getattr(extension.on_tool_call, "__func__", None)
        is not AIExtension.on_tool_call
    ]


async def _run_hook(extension: AIExtension, event: ToolCallEvent) -> None:
    try:
        await extension.on_tool_call(event)
    except Exception as e:
        # Only the type: the message could quote data the hook was handling.
        logger.error(
            "Extension %r failed in on_tool_call: %s", extension.id, type(e).__name__
        )


def start_hooks(
    listeners: list[AIExtension], event: ToolCallEvent
) -> list[asyncio.Task[None]]:
    tasks = [asyncio.create_task(_run_hook(e, event)) for e in listeners]
    for task in tasks:
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return tasks


async def wait_for_hooks(tasks: list[asyncio.Task[None]]) -> None:
    """Wait a short while. Neither the timeout nor the caller being cancelled
    stops the hooks."""
    await asyncio.wait(tasks, timeout=HOOK_WAIT_SECONDS)


async def drain_tool_call_hooks() -> None:
    """Give unfinished hooks a few seconds, then cancel them."""
    if not _tasks:
        return
    _, unfinished = await asyncio.wait(set(_tasks), timeout=SHUTDOWN_WAIT_SECONDS)
    if unfinished:
        logger.warning("Cancelling %d unfinished on_tool_call hooks", len(unfinished))
        for task in unfinished:
            task.cancel()
        await asyncio.gather(*unfinished, return_exceptions=True)
