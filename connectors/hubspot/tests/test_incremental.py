"""What an incremental sync reads, and what it removes."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from omni_connector import SyncMode

from hubspot_connector import HubSpotConnector
from tests.conftest import MockHubSpotAPI

NEW = "2999-01-01T00:00:00.000Z"


@pytest.fixture
def hubspot(mock_hubspot_api: MockHubSpotAPI) -> MockHubSpotAPI:
    mock_hubspot_api.reset()
    return mock_hubspot_api


@pytest.fixture
def sync(hubspot: MockHubSpotAPI, mock_hubspot_server: str):
    async def run(checkpoint: dict | None = None) -> MagicMock:
        ctx = MagicMock(spec=[])
        ctx.source_id = "src"
        ctx.sync_mode = SyncMode.INCREMENTAL if checkpoint else SyncMode.FULL
        ctx.documents_scanned = ctx.documents_emitted = 0
        ctx.is_cancelled = lambda: False
        ctx.content_storage = MagicMock()
        ctx.content_storage.save = AsyncMock(return_value="content")
        for method in (
            "emit",
            "emit_deleted",
            "emit_error",
            "emit_group_membership",
            "increment_scanned",
            "complete",
            "fail",
        ):
            setattr(ctx, method, AsyncMock())
        await HubSpotConnector().sync(
            {"api_url": mock_hubspot_server},
            {"access_token": "token"},
            checkpoint,
            ctx,
        )
        ctx.emitted = [c.args[0].external_id for c in ctx.emit.await_args_list]
        ctx.removed = [c.args[0] for c in ctx.emit_deleted.await_args_list]
        ctx.saved = ctx.complete.await_args.kwargs["checkpoint"]
        return ctx

    return run


def _touch(hubspot: MockHubSpotAPI, object_type: str, index: int) -> None:
    properties = hubspot.objects[object_type][index]["properties"]
    properties["lastmodifieddate"] = properties["hs_lastmodifieddate"] = NEW


async def test_reads_only_what_changed(hubspot, sync) -> None:
    hubspot.add_contact("1")
    hubspot.add_contact("2")
    hubspot.add_deal("3")
    first = await sync()

    _touch(hubspot, "contacts", 1)
    second = await sync(first.saved)

    assert second.emitted == ["contacts:2"]


async def test_removes_deleted_records(hubspot, sync) -> None:
    first = await sync()
    hubspot.archived = {"contacts": ["1"], "notes": ["2"]}

    full = await sync()
    assert full.removed == ["contacts:1", "notes:2"]
    # Deleted before the previous sync, so already removed.
    assert (await sync(first.saved)).removed == []


async def test_reads_everything_again_when_owners_change(hubspot, sync) -> None:
    hubspot.add_contact("1")
    first = await sync()

    hubspot.owners[0]["archived"] = True
    second = await sync(first.saved)

    assert second.emitted == ["contacts:1"]
    assert second.emit.await_args.args[0].permissions.users == []


async def test_a_type_that_failed_is_read_again(hubspot, sync) -> None:
    hubspot.add_contact("1")
    hubspot.add_deal("2")
    first = await sync()

    _touch(hubspot, "deals", 0)
    hubspot.forbidden_types = {"deals"}
    failed = await sync(first.saved)
    assert failed.saved["cursors"]["deals"] == first.saved["cursors"]["deals"]
    assert failed.saved["cursors"]["contacts"] > first.saved["cursors"]["contacts"]

    hubspot.forbidden_types = set()
    assert (await sync(failed.saved)).emitted == ["deals:2"]


async def test_attributes_for_search_filters(hubspot, sync) -> None:
    hubspot.add_ticket("1")
    document = (await sync()).emit.await_args.args[0]

    assert document.attributes["owner_email"] == "carl@example.com"
    assert document.attributes["priority"] == "HIGH"
    assert document.attributes["stage"] == "1"
    assert document.metadata.author == "carl@example.com"


async def test_a_revoked_key_fails_the_sync(hubspot, mock_hubspot_server) -> None:
    ctx = MagicMock(spec=[])
    ctx.source_id, ctx.sync_mode = "src", SyncMode.FULL
    ctx.is_cancelled = lambda: False
    for method in ("emit_error", "emit_group_membership", "complete", "fail"):
        setattr(ctx, method, AsyncMock())

    async def revoke(**_: object) -> None:
        hubspot.should_fail_auth = True

    ctx.emit_group_membership.side_effect = revoke
    await HubSpotConnector().sync(
        {"api_url": mock_hubspot_server}, {"access_token": "token"}, None, ctx
    )

    ctx.complete.assert_not_awaited()
    assert "Authentication failed" in ctx.fail.await_args.args[0]


async def test_meetings_sync_although_deleted_ones_cannot_be_listed(
    hubspot, sync
) -> None:
    hubspot.add_meeting("1")
    result = await sync()

    assert result.emitted == ["meetings:1"]
    assert "meetings" in result.saved["cursors"]
    assert result.emit.await_args.args[0].metadata.url.startswith(
        "https://app.hubspot.com/contacts/12345678/"
    )
