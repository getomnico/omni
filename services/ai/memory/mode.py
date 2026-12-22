"""Whether memory is on for a request."""

import logging
from enum import StrEnum

logger = logging.getLogger(__name__)


class MemoryMode(StrEnum):
    OFF = "off"
    ON = "on"

    @classmethod
    def parse(cls, raw: str | None) -> "MemoryMode | None":
        """The mode a stored setting stands for, or None when it is unset or unknown.

        `chat` and `full` are the levels memory had before it became on or off.
        """
        if not raw:
            return None
        match raw.lower():
            case "off":
                return cls.OFF
            case "on" | "chat" | "full":
                return cls.ON
            case _:
                logger.warning("Unknown memory mode: %r", raw)
                return None


def resolve_memory_mode(
    user_mode: MemoryMode | None, org_default: MemoryMode
) -> MemoryMode:
    """The org setting is a ceiling: a user can turn memory off, but not on against it."""
    if user_mode is None or org_default == MemoryMode.OFF:
        return org_default
    return user_mode
