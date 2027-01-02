"""Maps who can view a HubSpot record to Omni document permissions.

HubSpot lets admins decide, for each user, whether they can view all records,
their team's or only their own. Its API doesn't return these settings, so a
record is shared with the people who can always view it: its owner and the
account's super admins.
"""

import hashlib
import json
from dataclasses import dataclass

from omni_connector import DocumentPermissions


@dataclass(frozen=True)
class HubSpotAccess:
    super_admins_group: str
    super_admin_emails: list[str]
    # Active owners only, by owner id.
    owner_emails: dict[str, str]

    def owner_email(self, owner_id: str | None) -> str | None:
        return self.owner_emails.get(owner_id) if owner_id else None

    def owners_digest(self) -> str:
        """Changes when any record's owner resolves to someone else."""
        owners = json.dumps(sorted(self.owner_emails.items()))
        return hashlib.sha256(owners.encode()).hexdigest()

    def permissions(self, owner_id: str | None) -> DocumentPermissions:
        email = self.owner_email(owner_id)
        return DocumentPermissions(
            users=[email] if email else [],
            groups=[self.super_admins_group],
        )


def super_admins_group(source_id: str) -> str:
    return f"hubspot-super-admins:{source_id}"
