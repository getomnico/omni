from .types import AIExtension

# The ledger write path has no app state to read from, so the loaded list is
# also kept here. It is the same list object stored on ``AppState.extensions``.
_active: list[AIExtension] = []


def active_extensions() -> list[AIExtension]:
    return _active


def set_active_extensions(extensions: list[AIExtension]) -> None:
    global _active
    _active = extensions
