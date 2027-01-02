"""Maps who can open a document in paperless-ngx to Omni document permissions.

A document can be opened by its owner, by the users and groups it is shared
with and by superusers. One without an owner can be opened by every user. All of
them, superusers aside, also need the general permission to view documents.
"""

import hashlib
from dataclasses import dataclass

from omni_connector import DocumentPermissions

from .models import PaperlessDocumentAccess, PaperlessUser


@dataclass(frozen=True)
class AccessGroup:
    name: str
    display_name: str
    member_emails: list[str]


class AccessMapper:
    """Resolves paperless-ngx user and group ids. One instance per sync."""

    def __init__(self, source_id: str, users: list[PaperlessUser]) -> None:
        self._source_id = source_id
        self._viewers = {user.id: user for user in users if user.can_view_documents}

    @property
    def _all_users(self) -> str:
        return f"paperless-users:{self._source_id}"

    @property
    def _superusers(self) -> str:
        return f"paperless-superusers:{self._source_id}"

    def _group(self, group_id: int) -> str:
        return f"paperless-group:{self._source_id}:{group_id}"

    def permissions(self, access: PaperlessDocumentAccess) -> DocumentPermissions:
        if access.owner_id is None:
            return DocumentPermissions(groups=[self._all_users])
        users = [
            self._viewers[user_id]
            for user_id in {access.owner_id, *access.view_user_ids}
            if user_id in self._viewers
        ]
        groups = [self._group(group_id) for group_id in sorted(access.view_group_ids)]
        return DocumentPermissions(
            users=_emails(users), groups=[self._superusers, *groups]
        )

    def groups(self, referenced_group_ids: set[int]) -> list[AccessGroup]:
        """Members of every group that documents can refer to."""
        viewers = list(self._viewers.values())
        superusers = [user for user in viewers if user.is_superuser]
        groups = [
            AccessGroup(self._all_users, "Paperless users", _emails(viewers)),
            AccessGroup(self._superusers, "Paperless superusers", _emails(superusers)),
        ]
        for group_id in sorted(referenced_group_ids):
            members = [user for user in viewers if group_id in user.group_ids]
            groups.append(
                AccessGroup(
                    self._group(group_id),
                    f"Paperless group {group_id}",
                    _emails(members),
                )
            )
        return groups


def fingerprint(permissions: DocumentPermissions) -> str:
    return hashlib.sha256(permissions.model_dump_json().encode()).hexdigest()[:16]


def _emails(users: list[PaperlessUser]) -> list[str]:
    # Omni stores addresses in lowercase. In paperless-ngx they are optional.
    return sorted({user.email.lower() for user in users if user.email})
