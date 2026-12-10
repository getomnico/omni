from __future__ import annotations

import logging
from importlib.metadata import entry_points
from typing import TYPE_CHECKING

from .registry import set_active_extensions
from .types import AiExtension

if TYPE_CHECKING:
    from state import AppState

logger = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "omni_ai.extensions"


class ExtensionLoadError(RuntimeError):
    pass


def discover_extensions() -> list[AiExtension]:
    """Load every extension registered under the entry point group.

    An entry point may name an ``AiExtension`` instance, or a class or factory
    that returns one when called with no arguments.
    """
    extensions: list[AiExtension] = []
    seen_ids: set[str] = set()
    for entry_point in sorted(
        entry_points(group=ENTRY_POINT_GROUP), key=lambda ep: ep.name
    ):
        try:
            target = entry_point.load()
            extension = (
                target
                if isinstance(target, AiExtension) or not callable(target)
                else target()
            )
        except Exception as e:
            raise ExtensionLoadError(
                f"Failed to load extension entry point {entry_point.name!r} "
                f"({entry_point.value}): {e}"
            ) from e
        if not isinstance(extension, AiExtension):
            raise ExtensionLoadError(
                f"Extension entry point {entry_point.name!r} ({entry_point.value}) "
                f"did not produce an AiExtension, got {type(extension).__name__}"
            )
        try:
            extension_id = extension.id
        except AttributeError as e:
            raise ExtensionLoadError(
                f"Extension entry point {entry_point.name!r} has no id"
            ) from e
        if not isinstance(extension_id, str) or not extension_id:
            raise ExtensionLoadError(
                f"Extension entry point {entry_point.name!r} has no id"
            )
        if extension_id in seen_ids:
            raise ExtensionLoadError(f"Duplicate extension id {extension_id!r}")
        seen_ids.add(extension_id)
        extensions.append(extension)
    return extensions


async def start_extensions(app_state: AppState) -> None:
    """Load and start all extensions and keep them on the app state.

    Any failure is raised so that omni-ai does not start with an extension
    missing: a gate that silently failed to load would let every call through.
    """
    try:
        extensions = discover_extensions()
        started: list[AiExtension] = []
        for extension in extensions:
            try:
                await extension.startup(app_state)
            except Exception as e:
                await _shutdown_all(started)
                raise ExtensionLoadError(
                    f"Extension {extension.id!r} failed to start: {e}"
                ) from e
            started.append(extension)
    except ExtensionLoadError:
        logger.exception("omni-ai extension failed; refusing to start")
        raise

    app_state.extensions = extensions
    set_active_extensions(extensions)
    if extensions:
        logger.info(
            "Loaded omni-ai extensions: %s", ", ".join(e.id for e in extensions)
        )


async def stop_extensions(app_state: AppState) -> None:
    await _shutdown_all(app_state.extensions)
    app_state.extensions = []
    set_active_extensions([])


async def _shutdown_all(extensions: list[AiExtension]) -> None:
    for extension in reversed(extensions):
        try:
            await extension.shutdown()
        except Exception:
            logger.exception("Extension %r failed to shut down", extension.id)
