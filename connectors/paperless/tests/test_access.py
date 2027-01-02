"""Who can find a document, from a mock paperless-ngx server to the events a sync sends."""

import itertools
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from omni_connector import Document
from omni_connector.models import SyncMode
from paperless_connector.connector import PaperlessConnector
from tests.conftest import MockPaperlessAPI

USERS = "paperless-users:src"
SUPERUSERS = "paperless-superusers:src"


@dataclass
class Synced:
    documents: dict[int, Document] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    members: dict[str, list[str]] = field(default_factory=dict)
    checkpoint: dict[str, Any] | None = None
    error: str | None = None

    def readers(self, doc_id: int) -> set[str]:
        permissions = self.documents[doc_id].permissions
        assert permissions is not None
        assert not permissions.public
        emails = set(permissions.users)
        for group in permissions.groups:
            emails.update(self.members[group])
        return {email.removesuffix("@example.com") for email in emails}


@pytest.fixture
def paperless(mock_paperless_api: MockPaperlessAPI) -> MockPaperlessAPI:
    mock_paperless_api.reset()
    return mock_paperless_api


@pytest.fixture
def sync(paperless: MockPaperlessAPI, mock_paperless_server: str):
    state: dict[str, Any] = {}
    runs = itertools.count(1)

    async def run(
        checkpoint: dict[str, Any] | None = None,
        mode: SyncMode = SyncMode.INCREMENTAL,
        base_url: str | None = None,
    ) -> Synced:
        synced = Synced()

        async def emit(doc: Document) -> None:
            synced.documents[int(doc.external_id.rsplit(":", 1)[-1])] = doc

        async def emit_group(
            group_email: str, member_emails: list[str], group_name: str
        ) -> None:
            synced.members[group_email] = member_emails

        async def complete(checkpoint: dict[str, Any]) -> None:
            synced.checkpoint = checkpoint

        async def fail(error: str) -> None:
            synced.error = error

        ctx = MagicMock(spec=[])
        ctx.source_id = "src"
        ctx.sync_mode = mode
        ctx.sync_run_id = f"run-{next(runs)}"
        ctx.connector_state = dict(state)

        async def save_state(new_state: dict[str, Any]) -> None:
            state.clear()
            state.update(new_state)
            ctx.connector_state = dict(new_state)

        ctx.save_connector_state = save_state
        ctx.documents_scanned = ctx.documents_emitted = 0
        ctx.is_cancelled = lambda: False
        ctx.content_storage = MagicMock()
        ctx.content_storage.save = AsyncMock(return_value="content")
        ctx.increment_scanned = AsyncMock()
        ctx.emit_error = AsyncMock()
        ctx.save_checkpoint = AsyncMock()
        ctx.emit_deleted = AsyncMock(side_effect=synced.deleted.append)
        ctx.emit = emit
        ctx.emit_group_membership = emit_group
        ctx.complete = complete
        ctx.fail = fail
        await PaperlessConnector().sync(
            {"base_url": base_url or mock_paperless_server},
            {"api_key": "token"},
            checkpoint,
            ctx,
        )
        return synced

    return run


async def test_owned_document_is_for_its_owner_and_superusers(paperless, sync) -> None:
    paperless.add_document(1, "Contract", owner=1)
    synced = await sync()
    assert synced.readers(1) == {"ann", "root"}
    permissions = synced.documents[1].permissions
    assert permissions.users == ["ann@example.com"]
    assert permissions.groups == [SUPERUSERS]


async def test_sharing_adds_users_and_groups(paperless, sync) -> None:
    paperless.users += [
        paperless.user(4, "carl", groups=[7]),
        paperless.user(5, "dora", groups=[8]),
    ]
    paperless.add_document(1, "Contract", owner=1, view_users=[2], view_groups=[7])
    synced = await sync()
    assert synced.readers(1) == {"ann", "bob", "carl", "root"}
    assert synced.members["paperless-group:src:7"] == ["carl@example.com"]


async def test_unowned_document_is_for_all_paperless_users(paperless, sync) -> None:
    paperless.add_document(1, "Notice", owner=None)
    synced = await sync()
    assert synced.documents[1].permissions.groups == [USERS]
    assert synced.readers(1) == {"ann", "bob", "root"}


async def test_users_need_the_permission_to_view_documents(paperless, sync) -> None:
    paperless.users += [
        paperless.user(4, "carl", permissions=["view_tag"]),
        paperless.user(5, "dora", is_active=False),
        paperless.user(6, "eve", permissions=[], inherited=["documents.view_document"]),
    ]
    paperless.add_document(1, "Notice", owner=None)
    paperless.add_document(2, "Contract", owner=4, view_users=[5, 6])
    synced = await sync()
    assert synced.readers(1) == {"ann", "bob", "eve", "root"}
    assert synced.readers(2) == {"eve", "root"}


async def test_users_without_an_address_are_left_out(paperless, sync) -> None:
    paperless.users[0]["email"] = ""
    paperless.add_document(1, "Contract", owner=1)
    assert (await sync()).readers(1) == {"root"}


async def test_sync_fails_if_users_cannot_be_read(paperless, sync) -> None:
    paperless.add_document(1, "Notice", owner=None)
    paperless.can_read_users = False
    synced = await sync()
    assert "view users" in synced.error
    assert not synced.documents
    assert synced.checkpoint is None


async def test_sync_fails_if_permissions_are_missing(paperless, sync) -> None:
    paperless.add_document(1, "Notice", owner=None)
    del paperless.document(1)["owner"]
    synced = await sync()
    assert synced.error
    assert not synced.documents


async def test_changed_permissions_update_an_unmodified_document(
    paperless, sync
) -> None:
    for doc_id in (1, 2):
        paperless.add_document(doc_id, f"Doc {doc_id}", owner=1)
    first = await sync()
    assert set(first.documents) == {1, 2}

    second = await sync(first.checkpoint)
    assert not second.documents

    paperless.document(2)["permissions"]["view"]["users"] = [2]
    third = await sync(second.checkpoint)
    assert set(third.documents) == {2}
    assert third.readers(2) == {"ann", "bob", "root"}

    # ann's address is listed on her documents.
    paperless.users[0]["is_active"] = False
    fourth = await sync(third.checkpoint)
    assert fourth.readers(1) == {"root"}
    assert fourth.readers(2) == {"bob", "root"}


async def test_documents_indexed_by_an_older_release_are_sent_again(
    paperless, sync
) -> None:
    paperless.add_document(1, "Contract", owner=1)
    synced = await sync({"last_sync_at": "2026-12-01T00:00:00+00:00"})
    assert synced.readers(1) == {"ann", "root"}


async def test_full_sync_sends_all_documents(paperless, sync) -> None:
    paperless.add_document(1, "Contract", owner=1)
    first = await sync()
    again = await sync(first.checkpoint, mode=SyncMode.FULL)
    assert set(again.documents) == {1}


async def test_missing_documents_are_removed_once_confirmed(paperless, sync) -> None:
    for doc_id in (1, 2):
        paperless.add_document(doc_id, f"Doc {doc_id}", owner=1)
    first = await sync()

    paperless.skipped_once = {2}
    assert not (await sync(first.checkpoint)).deleted

    del paperless.documents[1]
    second = await sync(first.checkpoint)
    assert second.deleted == ["paperless:src:2"]
    assert not (await sync(second.checkpoint)).deleted

    paperless.documents.clear()
    empty = await sync(second.checkpoint)
    assert not empty.deleted
    assert empty.error


async def test_changes_sent_by_an_unfinished_sync_can_be_undone(
    paperless, sync
) -> None:
    for doc_id in (1, 2, 3):
        paperless.add_document(doc_id, f"Doc {doc_id}", owner=1)
    first = await sync()

    # The checkpoint of this sync is lost after it shared 1, removed 2 and added 4.
    paperless.document(1)["permissions"]["view"]["users"] = [2]
    removed = paperless.documents.pop(1)
    paperless.add_document(4, "Doc 4", owner=1)
    lost = await sync(first.checkpoint)
    assert lost.deleted == ["paperless:src:2"]

    paperless.document(1)["permissions"]["view"]["users"] = []
    paperless.documents[-1] = removed
    for _ in range(3):
        last = await sync(first.checkpoint)
        assert set(last.documents) == {1, 2}
        assert last.readers(1) == {"ann", "root"}
        assert last.deleted == ["paperless:src:4"]

    checkpoint = last.checkpoint
    for _ in range(3):
        settled = await sync(checkpoint)
        assert not settled.documents
        checkpoint = settled.checkpoint


async def test_sync_fails_if_names_cannot_be_read(paperless, sync) -> None:
    paperless.add_document(1, "Contract", owner=1)
    paperless.can_read_tags = False
    synced = await sync()
    assert "view tags" in synced.error
    assert synced.checkpoint is None


async def test_another_server_is_read_in_full(
    paperless, sync, mock_paperless_server
) -> None:
    for doc_id in (1, 2):
        paperless.add_document(doc_id, f"Doc {doc_id}", owner=1)
    first = await sync()
    del paperless.documents[1]
    other = mock_paperless_server.replace("localhost", "127.0.0.1")
    synced = await sync(first.checkpoint, base_url=other)
    assert set(synced.documents) == {1}
    assert synced.deleted == ["paperless:src:2"]
