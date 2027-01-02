"""Maps who can view a HubSpot record to Omni document permissions.

HubSpot lets admins decide, for each user, whether they can view all records,
their team's or only their own. Its API doesn't return these settings, so a
record is shared with the people who can always view it: its owner and the
account's super admins. An admin can tell Omni that every user can view all
records.
"""

from dataclasses import dataclass

from omni_connector import DocumentPermissions


@dataclass(frozen=True)
class HubSpotAccess:
    super_admins_group: str
    super_admin_emails: list[str]
    users_group: str
    user_emails: list[str]
    # Active owners only, by owner id.
    owner_emails: dict[str, str]
    # Set by an Omni admin, for accounts where this is how HubSpot is set up.
    users_view_all_records: bool

    def permissions(self, owner_id: str | None) -> DocumentPermissions:
        email = self.owner_emails.get(owner_id) if owner_id else None
        return DocumentPermissions(
            users=[email] if email else [],
            groups=(
                [self.super_admins_group, self.users_group]
                if self.users_view_all_records
                else [self.super_admins_group]
            ),
        )


def super_admins_group(source_id: str) -> str:
    return f"hubspot-super-admins:{source_id}"


def users_group(source_id: str) -> str:
    return f"hubspot-users:{source_id}"
