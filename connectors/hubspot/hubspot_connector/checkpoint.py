"""Where the next incremental sync starts."""

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class HubSpotCheckpoint:
    owners_digest: str
    # By object type, in epoch milliseconds. A type without one is listed in full.
    cursors: dict[str, int] = field(default_factory=dict)

    @classmethod
    def resume(
        cls, saved: dict[str, Any] | None, owners_digest: str
    ) -> "HubSpotCheckpoint":
        """Continue from `saved`, unless every record has to be read again.

        That's the case when owners changed, as it changes who can find records
        that weren't modified.
        """
        if not saved or saved.get("owners_digest") != owners_digest:
            return cls(owners_digest)
        return cls(owners_digest, dict(saved["cursors"]))

    def to_json(self) -> dict[str, Any]:
        return asdict(self)
