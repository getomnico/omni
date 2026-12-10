from .types import AiExtension

# The ledger write path has no app state to read from, so the loaded list is
# also kept here. It is the same list object stored on ``AppState.extensions``.
_active: list[AiExtension] = []


def active_extensions() -> list[AiExtension]:
    return _active


def set_active_extensions(extensions: list[AiExtension]) -> None:
    global _active
    _active = extensions
