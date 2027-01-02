"""Works out who can find ClickUp tasks and docs.

ClickUp's API tells who can open a space, folder, list or task. A task is shared
with a group for its list, or with a group of its own if it's private. Each sync
updates the members of these groups, so a change of access needs no change to
the tasks.

For docs, the API doesn't say whether one is private in its workspace, or who
it's shared with. It does return only docs that the token's owner can open, and
who created them. A doc is therefore for the token's owner and its creator, as
long as the creator can open the place the doc is in.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Mapping

from omni_connector import DocumentPermissions, SyncContext

from .client import ClickUpClient, ClickUpError, NotFoundError
from .models import (
    DOC_PARENT_KINDS,
    MEMBER_ROLES,
    ClickUpApiDoc,
    ClickUpApiTask,
    parse_member,
)

logger = logging.getLogger(__name__)

# What was last sent may not be what is indexed.
UNKNOWN = ""

HEARTBEAT_INTERVAL = 20


def fingerprint(emails: Iterable[str]) -> str:
    return hashlib.sha256("\n".join(emails).encode()).hexdigest()[:16]


class SentState:
    """Remembers a fingerprint of what was sent for each key of a workspace.

    What a sync sends is indexed even if the sync fails later. A key is therefore
    marked as unknown before something is sent for it, and gets its fingerprint
    only once the sync has succeeded.
    """

    def __init__(self, ctx: SyncContext, name: str) -> None:
        self._ctx = ctx
        self._name = name
        saved: dict[str, dict[str, str]] = ctx.connector_state.get(name, {})
        self._workspaces = {team_id: dict(keys) for team_id, keys in saved.items()}
        self._sent: dict[tuple[str, str], str | None] = {}

    def teams(self) -> set[str]:
        return set(self._workspaces)

    def keys(self, team_id: str) -> set[str]:
        return set(self._workspaces.get(team_id, {}))

    def is_current(self, team_id: str, key: str, value: str) -> bool:
        return self._workspaces.get(team_id, {}).get(key) == value

    async def prepare(self, team_id: str, keys: Iterable[str]) -> None:
        """Call this before sending something for the keys."""
        saved = self._workspaces.setdefault(team_id, {})
        changed: list[str] = []
        for key in keys:
            self._sent.pop((team_id, key), None)
            if saved.get(key) != UNKNOWN:
                changed.append(key)
        if changed:
            saved.update(dict.fromkeys(changed, UNKNOWN))
            await self._save()

    def sent(self, team_id: str, key: str, value: str | None) -> None:
        """Note what was sent, or None to forget the key."""
        self._sent[team_id, key] = value

    async def confirm(self) -> None:
        """Call this once the sync has succeeded."""
        if not self._sent:
            return
        for (team_id, key), value in self._sent.items():
            if value is None:
                self._workspaces[team_id].pop(key, None)
            else:
                self._workspaces[team_id][key] = value
        self._workspaces = {t: keys for t, keys in self._workspaces.items() if keys}
        await self._save()

    async def _save(self) -> None:
        await self._ctx.save_connector_state(
            {**self._ctx.connector_state, self._name: self._workspaces}
        )


class AccessReader:
    """Reads who can open the spaces, folders, lists and tasks of a workspace."""

    def __init__(self, client: ClickUpClient, workspace: Mapping[str, object]) -> None:
        self._client = client
        self.team_id = str(workspace["id"])
        members_value = workspace.get("members")
        members = [
            parse_member(member)
            for member in (members_value if isinstance(members_value, list) else [])
        ]
        self._emails = {m.user_id: m.email.lower() for m in members if m.email}
        # Guests see only what is shared with them.
        self._full_members = {m.user_id for m in members if m.role in MEMBER_ROLES}
        if not self._full_members:
            raise ClickUpError(
                f"ClickUp returned no roles for the members of workspace {self.team_id}"
            )
        self._user_ids: dict[tuple[str, str], set[str]] = {}

    async def user_ids(self, kind: str, object_id: str) -> set[str]:
        key = (kind, object_id)
        if key not in self._user_ids:
            private, shared_with = await self._client.get_access(
                self.team_id, kind, object_id
            )
            self._user_ids[key] = (
                shared_with if private else shared_with | self._full_members
            )
        return self._user_ids[key]

    async def emails(self, kind: str, object_id: str) -> list[str]:
        user_ids = await self.user_ids(kind, object_id)
        return sorted({self._emails[u] for u in user_ids if u in self._emails})

    async def doc_permissions(
        self, doc: ClickUpApiDoc, token_owner_email: str
    ) -> DocumentPermissions:
        emails = {token_owner_email.lower()}
        creator_id = str(doc["creator"])
        if creator_id in self._emails and await self._can_open_parent(creator_id, doc):
            emails.add(self._emails[creator_id])
        return DocumentPermissions(public=False, users=sorted(emails))

    async def _can_open_parent(self, user_id: str, doc: ClickUpApiDoc) -> bool:
        parent_type = int(doc["parent"]["type"])
        if parent_type not in DOC_PARENT_KINDS:
            return False
        kind = DOC_PARENT_KINDS[parent_type]
        if kind is None:
            return user_id in self._full_members
        try:
            return user_id in await self.user_ids(kind, str(doc["parent"]["id"]))
        except NotFoundError:
            return False


class TaskGroups:
    """Sends the groups that the tasks of a workspace are shared with."""

    def __init__(self, ctx: SyncContext, sent: SentState, reader: AccessReader) -> None:
        self._ctx = ctx
        self._sent = sent
        self._reader = reader
        # Keys whose object doesn't exist, or that the token's owner can't open.
        self._gone: set[str] = set()

    @property
    def team_id(self) -> str:
        return self._reader.team_id

    async def refresh(self, list_ids: Iterable[str]) -> None:
        """Update the groups of these lists, and of all groups sent before."""
        team_id = self._reader.team_id
        keys = self._sent.keys(team_id) | {f"list:{list_id}" for list_id in list_ids}
        failures: list[ClickUpError] = []
        changed: dict[str, list[str] | None] = {}
        for count, key in enumerate(sorted(keys)):
            if self._ctx.is_cancelled():
                return
            if count % HEARTBEAT_INTERVAL == 0:
                await self._ctx.heartbeat()
            try:
                emails = await self._read(key)
                if emails is None or not self._sent.is_current(
                    team_id, key, fingerprint(emails)
                ):
                    changed[key] = emails
            except ClickUpError as e:
                # The group keeps the members it has.
                failures.append(e)
                await self._ctx.emit_error(f"clickup:{key}:access", str(e))
        if failures and len(failures) == len(keys):
            raise ClickUpError(
                f"Can't read who has access to the ClickUp lists: {failures[0]}"
            )
        await self._sent.prepare(team_id, changed)
        for key, emails in changed.items():
            await send_group(self._ctx, self._sent, team_id, key, emails)

    async def group_for(self, task: ClickUpApiTask, own_access: bool) -> str:
        """Return the group for a task. `own_access` is whether the task may have
        other readers than its list."""
        team_id = self._reader.team_id
        task_key = f"task:{task['id']}"
        list_key = f"list:{task['list']['id']}"
        # A task can be shared with someone who can't open its list.
        if own_access or not await self._ensure(list_key):
            if not await self._ensure(task_key):
                raise ClickUpError("ClickUp doesn't say who can open this task")
            return group_name(self._ctx.source_id, task_key)
        if task_key in self._sent.keys(team_id):
            await send_group(self._ctx, self._sent, team_id, task_key, None)
        return group_name(self._ctx.source_id, list_key)

    async def _ensure(self, key: str) -> bool:
        """Make sure that the group exists, and return whether it has readers."""
        team_id = self._reader.team_id
        if key in self._gone:
            return False
        if key not in self._sent.keys(team_id):
            emails = await self._read(key)
            if emails is None:
                return False
            await send_group(self._ctx, self._sent, team_id, key, emails)
        return True

    async def _read(self, key: str) -> list[str] | None:
        kind, object_id = key.split(":", 1)
        try:
            return await self._reader.emails(kind, object_id)
        except NotFoundError:
            self._gone.add(key)
            return None


def group_name(source_id: str, key: str) -> str:
    return f"clickup:{source_id}:{key}"


async def send_group(
    ctx: SyncContext, sent: SentState, team_id: str, key: str, emails: list[str] | None
) -> None:
    """Send the members of a group, or None to empty and forget it."""
    if emails is not None and sent.is_current(team_id, key, fingerprint(emails)):
        return
    await sent.prepare(team_id, [key])
    await ctx.emit_group_membership(
        group_email=group_name(ctx.source_id, key),
        member_emails=emails or [],
        group_name=f"ClickUp {key.replace(':', ' ')}",
    )
    sent.sent(team_id, key, None if emails is None else fingerprint(emails))


async def remove_docs(
    ctx: SyncContext, sent: SentState, team_id: str, listed: set[str]
) -> None:
    """Remove the workspace's docs that aren't in `listed`."""
    missing = sorted(sent.keys(team_id) - listed)
    await sent.prepare(team_id, missing)
    for doc_id in missing:
        await ctx.emit_deleted(f"clickup:doc:{doc_id}")
        sent.sent(team_id, doc_id, None)
