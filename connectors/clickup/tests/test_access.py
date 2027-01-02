"""Who can find ClickUp tasks and docs, and when they are sent again or removed."""

import copy
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from omni_connector import SyncMode
from omni_connector.testing import get_events, wait_for_sync

from clickup_connector import ClickUpConnector
from clickup_connector.client import ClickUpClient, ClickUpError
from clickup_connector.config import CLOCK_TOLERANCE_MS, READ_ALL_TASKS_INTERVAL_MS

TASK, SPACE, FOLDER, LIST, EVERYTHING, WORKSPACE = 1, 4, 5, 6, 7, 12
OWNER, ANN, BOB, GUEST, OTHER_GUEST, NO_ROLE = range(1, 7)


class FakeContext:
    def __init__(self, state: dict, mode: SyncMode, resume: bool) -> None:
        self.source_id = "src"
        self.connector_state = state
        self.sync_mode = mode
        self.is_resume = resume
        self.content_storage = SimpleNamespace(save=self._save_content)
        self.docs: dict[str, Any] = {}
        self.tasks: dict[str, str] = {}
        self.errors: list[str] = []
        self.heartbeats = 0
        self.deleted: list[str] = []
        self.members: dict[str, list[str]] = {}
        # Groups of older releases, which only get emptied.
        self.old_groups: dict[str, list[str]] = {}
        self.checkpoint: dict | None = None
        self.completed = False
        self.failed: str | None = None
        self.fail_to_complete = False
        self.documents_scanned = self.documents_emitted = 0

    async def _save_content(self, content: str, content_type: str) -> str:
        return "content"

    def is_cancelled(self) -> bool:
        return False

    async def increment_scanned(self) -> None:
        pass

    async def emit(self, doc: Any) -> None:
        _, kind, object_id = doc.external_id.split(":")
        if kind == "task":
            (group,) = doc.permissions.groups
            assert not doc.permissions.public and not doc.permissions.users
            self.tasks[object_id] = group
            return
        assert self.connector_state["indexed_docs"]["t"][object_id] == ""
        self.docs[object_id] = doc.permissions

    async def emit_deleted(self, external_id: str) -> None:
        self.deleted.append(external_id)

    async def heartbeat(self) -> None:
        self.heartbeats += 1

    async def emit_error(self, external_id: str, error: str) -> None:
        self.errors.append(external_id)

    async def emit_group_membership(
        self, group_email: str, member_emails: list[str], group_name: str
    ) -> None:
        if group_email.startswith("clickup:src:"):
            self.members[group_email] = member_emails
        else:
            self.old_groups[group_email] = member_emails

    async def save_checkpoint(self, checkpoint: dict) -> None:
        self.checkpoint = checkpoint

    async def save_connector_state(self, state: dict) -> None:
        # As stored: later changes to the same objects don't count.
        self.connector_state = copy.deepcopy(state)

    async def complete(self, checkpoint: dict) -> None:
        if self.fail_to_complete:
            raise RuntimeError("sync interrupted")
        self.checkpoint = checkpoint
        self.completed = True

    async def fail(self, error: str) -> None:
        self.failed = error


def member(user_id: int, name: str, role: int = 3) -> dict[str, Any]:
    user = {"id": user_id, "username": name, "email": f"{name.capitalize()}@test.com"}
    return {"user": user, "role": role}


@pytest.fixture
def clickup(mock_clickup_api, mock_clickup_server):
    api = mock_clickup_api
    api.reset()
    members = [
        member(OWNER, "owner", 1),
        member(ANN, "ann"),
        member(BOB, "bob"),
        member(GUEST, "guest", 4),
        # The role may also be part of the user.
        {"user": {**member(OTHER_GUEST, "other")["user"], "role": 4}},
        {"user": member(NO_ROLE, "norole")["user"]},
    ]
    api.add_workspace("t", "Team", members=members)
    api.add_space("t", "open", "Open")
    api.add_folder("open", "open-folder")
    api.add_list_in_folder("open-folder", "open-list")
    api.add_space("t", "private", "Private")
    api.set_private("space/private", [ANN])
    api.set_private("folder/private-folder", [ANN], itself=False)
    api.set_private("list/private-list", [ANN], itself=False)
    api.add_folderless_list("open", "secret-list")
    api.set_private("list/secret-list", [OWNER, ANN, GUEST])
    api.add_folder("private", "private-folder")
    api.add_folderless_list("private", "private-list")
    return api


@pytest.fixture
def sync(mock_clickup_server):
    async def run(
        previous: FakeContext | None = None,
        mode: SyncMode = SyncMode.INCREMENTAL,
        resume: bool = False,
        interrupted: bool = False,
        **config: object,
    ) -> FakeContext:
        ctx = FakeContext(previous.connector_state if previous else {}, mode, resume)
        ctx.fail_to_complete = interrupted
        await ClickUpConnector().sync(
            {"api_url": mock_clickup_server, **config},
            {"token": "pk"},
            previous.checkpoint if previous else None,
            ctx,
        )
        return ctx

    return run


@pytest.mark.parametrize(
    "creator, parent, expected",
    [
        (ANN, (WORKSPACE, "t"), ["ann", "owner"]),
        (ANN, (EVERYTHING, "t"), ["ann", "owner"]),
        (BOB, (SPACE, "open"), ["bob", "owner"]),
        (OWNER, (SPACE, "private"), ["owner"]),
        (ANN, (SPACE, "private"), ["ann", "owner"]),
        (ANN, (FOLDER, "private-folder"), ["ann", "owner"]),
        (ANN, (LIST, "secret-list"), ["ann", "owner"]),
        (BOB, (FOLDER, "open-folder"), ["bob", "owner"]),
        (BOB, (LIST, "open-list"), ["bob", "owner"]),
        (BOB, (TASK, "task"), ["bob", "owner"]),
        (OWNER, (WORKSPACE, "t"), ["owner"]),
        # The creator may not be able to open the doc any more.
        (BOB, (SPACE, "private"), ["owner"]),
        (BOB, (FOLDER, "private-folder"), ["owner"]),
        (BOB, (LIST, "private-list"), ["owner"]),
        (BOB, (LIST, "secret-list"), ["owner"]),
        (GUEST, (WORKSPACE, "t"), ["owner"]),
        (OTHER_GUEST, (WORKSPACE, "t"), ["owner"]),
        (NO_ROLE, (WORKSPACE, "t"), ["owner"]),
        (99, (WORKSPACE, "t"), ["owner"]),
        (ANN, (SPACE, "unknown"), ["owner"]),
        (ANN, (99, "x"), ["owner"]),
    ],
)
async def test_doc_is_for_its_creator_and_the_token_owner(
    clickup, sync, creator, parent, expected
) -> None:
    clickup.missing.add("space/unknown")
    clickup.add_doc("t", "1", creator, parent)
    ctx = await sync()
    assert ctx.failed is None
    permissions = ctx.docs["1"]
    assert not permissions.public
    assert permissions.groups == []
    assert permissions.users == [f"{name}@test.com" for name in expected]


async def test_unchanged_docs_are_sent_once(clickup, sync) -> None:
    clickup.docs_page_size = 2
    for doc_id in "12345":
        clickup.add_doc("t", doc_id, ANN, (WORKSPACE, "t"))
    first = await sync()
    assert set(first.docs) == set("12345")
    second = await sync(first)
    assert second.completed and not second.docs and not second.deleted
    full = await sync(second, mode=SyncMode.FULL)
    assert set(full.docs) == set("12345")
    assert not (await sync(full)).docs


async def test_docs_indexed_by_an_older_release_are_sent_again(clickup, sync) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    older = await sync()
    older.connector_state = {}
    assert set((await sync(older)).docs) == {"1"}


async def test_change_of_access_is_sent_without_a_change_to_the_doc(
    clickup, sync
) -> None:
    doc = clickup.add_doc("t", "1", BOB, (SPACE, "open"))
    clickup.add_doc("t", "2", ANN, (SPACE, "open"))
    first = await sync()
    doc["parent"] = {"type": SPACE, "id": "private"}
    second = await sync(first)
    assert {k: v.users for k, v in second.docs.items()} == {"1": ["owner@test.com"]}


async def test_docs_sent_by_an_unfinished_sync_are_sent_again(clickup, sync) -> None:
    doc = clickup.add_doc("t", "1", BOB, (SPACE, "private"))
    first = await sync()
    doc["parent"] = {"type": SPACE, "id": "open"}
    interrupted = await sync(first, interrupted=True)
    assert interrupted.failed and interrupted.docs
    doc["parent"] = {"type": SPACE, "id": "private"}
    interrupted.checkpoint = first.checkpoint
    third = await sync(interrupted)
    assert third.docs["1"].users == ["owner@test.com"]


async def test_doc_that_could_not_be_read_is_sent_by_the_next_sync(
    clickup, sync
) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    clickup.add_doc("t", "2", ANN, (WORKSPACE, "t"))
    clickup.failing_paths.add("/api/v3/workspaces/t/docs/1/pages")
    first = await sync()
    assert set(first.docs) == {"2"}
    clickup.failing_paths.clear()
    assert set((await sync(first)).docs) == {"1"}


async def test_listing_without_docs_removes_nothing(clickup, sync, monkeypatch) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    first = await sync()
    request = ClickUpClient._request

    async def without_docs(self, method, path, **kwargs):
        data = await request(self, method, path, **kwargs)
        return {} if path.endswith("/docs") else data

    monkeypatch.setattr(ClickUpClient, "_request", without_docs)
    second = await sync(first)
    assert second.failed and not second.deleted


async def test_docs_after_an_empty_page_are_listed(clickup, sync, monkeypatch) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    list_page = ClickUpClient.list_docs_page

    async def empty_first(self, team_id, cursor=None):
        return ([], "0") if cursor is None else await list_page(self, team_id, cursor)

    monkeypatch.setattr(ClickUpClient, "list_docs_page", empty_first)
    assert set((await sync()).docs) == {"1"}


async def test_docs_that_are_no_longer_listed_are_removed(clickup, sync) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    clickup.add_doc("t", "2", ANN, (SPACE, "open"))
    first = await sync()
    removed = clickup.docs["t"].pop(0)
    interrupted = await sync(first, interrupted=True)
    second = await sync(interrupted)
    assert interrupted.deleted == second.deleted == ["clickup:doc:1"]
    assert (await sync(second)).deleted == []
    clickup.docs["t"].append(removed)
    assert set((await sync(second)).docs) == {"1"}


@pytest.mark.parametrize(
    "config", [{"include_docs": False}, {"space_filters": ["open"]}]
)
async def test_docs_that_are_no_longer_synced_are_removed(
    clickup, sync, config
) -> None:
    clickup.add_doc("t", "1", ANN, (SPACE, "private"))
    first = await sync()
    second = await sync(first, **config)
    assert second.deleted == ["clickup:doc:1"]


async def test_docs_of_a_workspace_the_token_lost_are_removed(clickup, sync) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    first = await sync()
    clickup.workspaces.clear()
    clickup.add_workspace("other")
    assert (await sync(first)).deleted == ["clickup:doc:1"]


async def test_resumed_sync_keeps_docs_it_did_not_list(clickup, sync) -> None:
    clickup.docs_page_size = 1
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    clickup.add_doc("t", "2", ANN, (WORKSPACE, "t"))
    first = await sync()
    first.checkpoint["workspaces"]["t"]["in_progress"] = {
        "phase": "docs",
        "doc_cursor": "1",
    }
    resumed = await sync(first, resume=True)
    assert resumed.completed and resumed.deleted == []


async def test_sync_fails_if_the_spaces_can_not_be_read(
    clickup, sync, monkeypatch
) -> None:
    clickup.add_doc("t", "1", ANN, (SPACE, "open"))

    async def unavailable(self, space_id):
        raise ClickUpError("Server error 503")

    monkeypatch.setattr(ClickUpClient, "list_folders", unavailable)
    ctx = await sync()
    assert ctx.failed
    assert not ctx.docs


async def test_doc_keeps_its_access_if_the_place_can_not_be_read(clickup, sync) -> None:
    clickup.add_doc("t", "1", ANN, (FOLDER, "open-folder"))
    clickup.add_doc("t", "2", ANN, (WORKSPACE, "t"))
    first = await sync()
    clickup.failing_paths.add("folder/open-folder")
    second = await sync(first, mode=SyncMode.FULL)
    assert second.completed and not second.deleted
    assert set(second.docs) == {"2"}
    clickup.failing_paths.clear()
    assert set((await sync(second)).docs) == {"1"}


def group(key: str) -> str:
    return f"clickup:src:{key}"


def add_task(clickup, task_id: str, list_id: str) -> dict[str, Any]:
    clickup.add_task("t", task_id=task_id, list_id=list_id)
    return clickup.tasks["t"][-1]


FULL_MEMBERS = ["ann@test.com", "bob@test.com", "owner@test.com"]


async def test_tasks_are_for_the_readers_of_their_list(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    add_task(clickup, "2", "private-list")
    add_task(clickup, "3", "secret-list")
    ctx = await sync()
    assert ctx.failed is None
    assert ctx.tasks == {
        "1": group("list:open-list"),
        "2": group("list:private-list"),
        "3": group("list:secret-list"),
    }
    assert ctx.members == {
        group("list:open-list"): FULL_MEMBERS,
        group("list:private-list"): ["ann@test.com"],
        group("list:secret-list"): ["ann@test.com", "guest@test.com", "owner@test.com"],
    }


async def test_private_task_has_its_own_readers(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    clickup.set_private("task/1", [BOB])
    first = await sync()
    assert first.tasks == {"1": group("task:1")}
    assert first.members[group("task:1")] == ["bob@test.com"]

    clickup.set_private("task/1", [ANN])
    second = await sync(first)
    assert second.tasks == {}
    assert second.members == {group("task:1"): ["ann@test.com"]}


async def test_doc_removed_by_an_unfinished_sync_is_sent_again(clickup, sync) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    first = await sync()
    docs = clickup.docs.pop("t")
    interrupted = await sync(first, interrupted=True)
    assert interrupted.deleted == ["clickup:doc:1"]
    clickup.docs["t"] = docs
    assert set((await sync(interrupted)).docs) == {"1"}


async def test_list_that_becomes_private_changes_only_its_group(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    assert (await sync(first)).members == {}
    clickup.set_private("list/open-list", [BOB])
    second = await sync(first)
    assert second.tasks == {}
    assert second.members == {group("list:open-list"): ["bob@test.com"]}


async def test_group_sent_by_an_unfinished_sync_is_sent_again(clickup, sync) -> None:
    first = await sync()
    clickup.set_private("list/open-list", [BOB])
    interrupted = await sync(first, interrupted=True)
    del clickup.private["list/open-list"]
    third = await sync(interrupted)
    assert third.members == {group("list:open-list"): FULL_MEMBERS}


async def test_list_the_token_can_not_open_any_more_has_no_readers(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.lists_in_folder.clear()
    clickup.missing.add("list/open-list")
    second = await sync(first)
    assert second.members == {group("list:open-list"): []}
    assert (await sync(second)).members == {}


async def test_list_that_can_not_be_read_keeps_its_readers(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.failing_paths.add("list/open-list")
    clickup.set_private("list/private-list", [BOB], itself=False)
    second = await sync(first)
    assert second.completed
    assert second.members == {group("list:private-list"): ["bob@test.com"]}
    assert second.errors == ["clickup:list:open-list:access"]


async def test_sync_fails_if_no_list_can_be_read(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    for list_id in ("open-list", "private-list", "secret-list"):
        clickup.failing_paths.add(f"list/{list_id}")
    ctx = await sync()
    assert ctx.failed and not ctx.tasks


async def test_role_may_be_part_of_the_user(clickup, sync) -> None:
    clickup.workspaces[0]["members"] = [
        {"user": {**member(ANN, "ann")["user"], "role": 3}},
        {"user": {**member(GUEST, "guest")["user"], "role": 4}},
    ]
    assert (await sync()).members[group("list:open-list")] == ["ann@test.com"]


async def test_sync_fails_without_member_roles(clickup, sync) -> None:
    clickup.workspaces[0]["members"] = [{"user": member(ANN, "ann")["user"]}]
    add_task(clickup, "1", "open-list")
    ctx = await sync()
    assert ctx.failed and not ctx.tasks and not ctx.members


async def test_task_that_could_not_be_read_is_sent_by_the_next_sync(
    clickup, sync
) -> None:
    for task_id in "123":
        add_task(clickup, task_id, "open-list")
    clickup.failing_paths |= {"task/1", "task/2"}
    first = await sync()
    assert set(first.tasks) == {"3"} and first.completed
    clickup.failing_paths.remove("task/1")
    second = await sync(first)
    assert set(second.tasks) == {"1"}
    del clickup.tasks["t"][1]
    third = await sync(second)
    assert third.tasks == {} and third.deleted == ["clickup:task:2"]
    fourth = await sync(third)
    assert fourth.tasks == {} and fourth.deleted == []


def read_tasks_long_ago(ctx) -> None:
    ctx.checkpoint["workspaces"]["t"]["tasks_read_at"] -= READ_ALL_TASKS_INTERVAL_MS


async def test_tasks_indexed_by_an_older_release_are_sent_again(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    assert (await sync(first)).tasks == {}
    del first.checkpoint["workspaces"]["t"]["tasks_read_at"]
    assert set((await sync(first)).tasks) == {"1"}


@pytest.mark.parametrize("read_all", [True, False])
async def test_resumed_sync_notes_when_the_read_began(clickup, sync, read_all) -> None:
    add_task(clickup, "1", "open-list")
    older = await sync()
    state = older.checkpoint["workspaces"]["t"]
    began_at = state["tasks_read_at"] if read_all else None
    state |= {
        "tasks_read_at": None,
        "in_progress": {
            "phase": "tasks",
            "task_page": 0,
            "task_offset": 1,
            "tasks_read_at": began_at,
        },
    }
    resumed = await sync(older, resume=True)
    assert resumed.completed and resumed.tasks == {}
    # The resumed sync didn't read every task, so the next one does.
    assert set((await sync(resumed)).tasks) == {"1"}


async def test_task_that_becomes_private_without_an_update(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.set_private("task/1", [BOB])
    read_tasks_long_ago(first)
    second = await sync(first)
    assert second.tasks == {"1": group("task:1")}
    assert second.members == {group("task:1"): ["bob@test.com"]}
    assert (await sync(second)).tasks == {}


async def test_task_that_is_open_again_gives_up_its_group(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    clickup.set_private("task/1", [BOB])
    first = await sync()
    clickup.private.clear()
    clickup.private_itself.clear()
    read_tasks_long_ago(first)
    second = await sync(first)
    assert second.tasks == {"1": group("list:open-list")}
    assert second.members[group("task:1")] == []
    assert "task:1" not in second.connector_state["task_groups"]["t"]


async def test_subtask_of_a_private_task_has_its_own_readers(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")["parent"] = "0"
    clickup.set_private("task/1", [BOB], itself=False)
    ctx = await sync()
    assert ctx.tasks == {"1": group("task:1")}
    assert ctx.members[group("task:1")] == ["bob@test.com"]


@pytest.mark.parametrize("field", ["private", "parent_private"])
async def test_task_has_its_own_readers_if_a_field_is_missing(
    clickup, sync, field
) -> None:
    add_task(clickup, "1", "open-list")["parent"] = "0"
    clickup.acl_fields["task/1"] = {field: None}
    assert (await sync()).tasks == {"1": group("task:1")}


async def test_private_task_is_found_again_when_access_returns(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    clickup.set_private("task/1", [BOB])
    first = await sync()
    clickup.missing.add("task/1")
    second = await sync(first)
    assert second.members == {group("task:1"): []}
    clickup.missing.clear()
    read_tasks_long_ago(second)
    assert (await sync(second)).members == {group("task:1"): ["bob@test.com"]}


async def test_task_in_a_list_the_token_can_not_open(clickup, sync) -> None:
    add_task(clickup, "1", "elsewhere")
    add_task(clickup, "2", "elsewhere")
    clickup.missing.add("list/elsewhere")
    clickup.set_private("task/1", [OWNER], itself=False)
    clickup.set_private("task/2", [OWNER], itself=False)
    ctx = await sync()
    assert ctx.tasks == {"1": group("task:1"), "2": group("task:2")}
    assert ctx.members[group("task:1")] == ["owner@test.com"]


async def test_task_still_shared_after_the_token_lost_its_list(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.lists_in_folder.clear()
    clickup.missing.add("list/open-list")
    clickup.set_private("task/1", [OWNER], itself=False)
    read_tasks_long_ago(first)
    second = await sync(first)
    assert second.tasks == {"1": group("task:1")}
    assert second.members[group("task:1")] == ["owner@test.com"]


@pytest.mark.parametrize("answer", ["not found", "not authorized"])
async def test_task_the_token_can_not_open_any_more_is_removed(
    clickup, sync, answer
) -> None:
    add_task(clickup, "1", "open-list")
    add_task(clickup, "2", "open-list")
    first = await sync()
    task = clickup.tasks["t"].pop(0)
    if answer == "not authorized":
        clickup.unauthorized.add("task/1")
    assert (await sync(first)).deleted == []
    read_tasks_long_ago(first)
    second = await sync(first)
    assert second.completed and second.deleted == ["clickup:task:1"]
    assert (await sync(second, mode=SyncMode.FULL)).deleted == []
    clickup.unauthorized.clear()
    clickup.tasks["t"].append(task)
    assert set((await sync(second, mode=SyncMode.FULL)).tasks) == {"1", "2"}


async def test_task_removed_by_an_unfinished_sync_is_removed_again(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.tasks["t"].clear()
    interrupted = await sync(first, mode=SyncMode.FULL, interrupted=True)
    assert interrupted.deleted == ["clickup:task:1"]
    again = await sync(interrupted, mode=SyncMode.FULL)
    assert again.deleted == ["clickup:task:1"]


async def test_task_missing_in_the_listing_by_accident_is_kept(
    clickup, sync, monkeypatch
) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()

    async def no_tasks(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(ClickUpClient, "list_tasks_page", no_tasks)
    second = await sync(first, mode=SyncMode.FULL)
    assert second.deleted == [] and set(second.tasks) == {"1"}


async def test_task_whose_access_is_not_authorized_does_not_stop_later_syncs(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")
    add_task(clickup, "2", "open-list")
    clickup.unauthorized.add("task/1")
    first = await sync()
    assert first.completed and set(first.tasks) == {"2"}
    second = await sync(first)
    assert second.completed and second.deleted == ["clickup:task:1"]


async def test_task_changed_during_the_read_is_read_again(clickup, sync) -> None:
    now = int(time.time() * 1000)
    add_task(clickup, "1", "open-list")["date_updated"] = str(now + 60_000)
    first = await sync()
    last = first.checkpoint["workspaces"]["t"]["last_task_updated_ts"]
    assert now - 2 * CLOCK_TOLERANCE_MS < last < now


async def test_task_that_fails_again_after_a_retry_is_kept_for_later(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")
    add_task(clickup, "2", "open-list")
    clickup.failing_paths.add("task/1")
    first = await sync()
    clickup.failing_paths.clear()
    send = ClickUpConnector._send_task
    calls = 0

    async def fail_the_second_time(self, *args: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("fails")
        await send(self, *args)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ClickUpConnector, "_send_task", fail_the_second_time)
        second = await sync(first, mode=SyncMode.FULL)
    assert calls == 3
    assert set((await sync(second)).tasks) == {"1"}


async def test_guest_of_an_open_list_finds_its_tasks(clickup, sync) -> None:
    clickup.shared["list/open-list"] = [GUEST]
    ctx = await sync()
    assert ctx.members[group("list:open-list")] == sorted(
        [*FULL_MEMBERS, "guest@test.com"]
    )


async def test_task_that_can_not_be_mapped_does_not_stop_later_syncs(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")["tags"] = [None]
    add_task(clickup, "2", "open-list")
    first = await sync()
    second = await sync(first)
    assert first.completed and second.completed
    assert set(first.tasks) == {"2"}
    assert second.errors == ["clickup:task:1"]


async def test_assignee_without_a_username(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")["assignees"] = [
        {"username": None, "email": "new@test.com"}
    ]
    assert set((await sync()).tasks) == {"1"}


async def test_connection_error_for_one_list_does_not_stop_the_sync(
    clickup, sync, monkeypatch
) -> None:
    request = httpx.AsyncClient.request

    async def fail_for_one_list(self, method, url, **kwargs):
        if "/list/open-list/acls" in str(url):
            raise httpx.ReadTimeout("timeout")
        return await request(self, method, url, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "request", fail_for_one_list)
    ctx = await sync()
    assert ctx.completed
    assert group("list:open-list") not in ctx.members
    assert group("list:private-list") in ctx.members


async def test_long_access_reads_show_that_the_sync_is_working(clickup, sync) -> None:
    for number in range(50):
        clickup.add_folderless_list("open", f"list-{number}")
    first = await sync()
    assert (await sync(first)).heartbeats >= 3


async def test_groups_of_a_workspace_the_token_lost_are_emptied(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.workspaces.clear()
    clickup.add_workspace("other")
    assert (await sync(first)).members[group("list:open-list")] == []


@pytest.mark.integration
async def test_doc_permissions_through_the_connector_manager(
    harness, seed, clickup, mock_clickup_server, cm_client
) -> None:
    clickup.add_doc("t", "1", ANN, (WORKSPACE, "t"))
    source_id = await seed.create_source(
        source_type="clickup", config={"api_url": mock_clickup_server}
    )
    await seed.create_credentials(source_id, {"token": "pk"})

    for _ in range(2):
        response = await cm_client.post("/sync", json={"source_id": source_id})
        assert response.status_code == 200, response.text
        row = await wait_for_sync(
            harness.db_pool, response.json()["sync_run_id"], timeout=30
        )
        assert row["status"] == "completed", row.get("error_message")
        # The second sync finds nothing new.
        events = [
            event["payload"]
            for event in await get_events(harness.db_pool, source_id)
            if event["payload"].get("document_id") == "clickup:doc:1"
        ]
        assert len(events) == 1
        assert events[0]["permissions"]["public"] is False
        assert events[0]["permissions"]["groups"] == []
        assert events[0]["permissions"]["users"] == ["ann@test.com", "owner@test.com"]


async def test_private_task_is_removed_while_its_readers_can_not_be_read(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.set_private("task/1", [BOB])
    clickup.failing_entries.add("task/1")
    read_tasks_long_ago(first)
    second = await sync(first)
    assert second.deleted == ["clickup:task:1"] and second.tasks == {}

    clickup.failing_entries.clear()
    assert (await sync(second)).tasks == {"1": group("task:1")}


async def test_groups_of_older_releases_are_emptied_once(clickup, sync) -> None:
    first = await sync()
    assert first.old_groups == {
        "clickup:workspace:t": [],
        "clickup:space:open": [],
        "clickup:space:private": [],
    }
    assert (await sync(first)).old_groups == {}


async def test_groups_of_older_releases_are_emptied_again_after_a_failure(
    clickup, sync
) -> None:
    first = await sync(interrupted=True)
    assert (await sync(first)).old_groups.keys() == first.old_groups.keys()


async def test_tasks_of_a_lost_workspace_are_removed(clickup, sync) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.workspaces.clear()
    clickup.add_workspace("other", "Other", members=[member(OWNER, "owner", 1)])
    assert "clickup:task:1" in (await sync(first)).deleted


async def test_task_moved_to_a_list_that_can_not_be_read_is_removed(
    clickup, sync
) -> None:
    add_task(clickup, "1", "open-list")
    first = await sync()
    clickup.tasks["t"][-1]["list"] = {"id": "private-list"}
    first.connector_state["task_groups"]["t"].pop("list:private-list", None)
    clickup.failing_entries.add("list/private-list")
    read_tasks_long_ago(first)
    assert (await sync(first)).deleted == ["clickup:task:1"]


async def test_all_docs_are_read_when_all_tasks_are(clickup, sync) -> None:
    clickup.add_doc("t", "d", creator=ANN, parent=(WORKSPACE, "t"))
    first = await sync()
    # Long after the doc was made, so the clock margin doesn't send it again.
    first.checkpoint["workspaces"]["t"]["last_doc_updated_ts"] = 10**15
    second = await sync(first)
    assert second.docs == {}

    read_tasks_long_ago(second)
    assert set((await sync(second)).docs) == {"d"}


async def test_moved_task_that_cannot_be_sent_is_removed(clickup, sync, monkeypatch):
    task = add_task(clickup, "1", "open-list")
    first = await sync()
    task["list"] = {"id": "secret-list"}

    async def fail(self, task_id):
        raise ClickUpError("Server error 503")

    monkeypatch.setattr(ClickUpClient, "get_task_comments", fail)
    second = await sync(first, mode=SyncMode.FULL)

    assert second.deleted == ["clickup:task:1"]
    assert second.tasks == {}
