"""Who can find a record, from a mock HubSpot server to the events a sync sends."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from hubspot_connector import HubSpotConnector
from tests.conftest import MockHubSpotAPI

SUPER_ADMINS = "hubspot-super-admins:src"
USERS = "hubspot-users:src"


@pytest.fixture
def hubspot(mock_hubspot_api: MockHubSpotAPI) -> MockHubSpotAPI:
    mock_hubspot_api.reset()
    return mock_hubspot_api


@pytest.fixture
def sync(hubspot: MockHubSpotAPI, mock_hubspot_server: str):
    async def run(**config: object) -> MagicMock:
        ctx = MagicMock(spec=[])
        ctx.source_id = "src"
        ctx.documents_scanned = ctx.documents_emitted = 0
        ctx.is_cancelled = lambda: False
        ctx.content_storage = MagicMock()
        ctx.content_storage.save = AsyncMock(return_value="content")
        for method in (
            "emit",
            "emit_error",
            "emit_group_membership",
            "increment_scanned",
            "complete",
            "fail",
        ):
            setattr(ctx, method, AsyncMock())
        await HubSpotConnector().sync(
            {"api_url": mock_hubspot_server, **config},
            {"access_token": "token"},
            None,
            ctx,
        )
        ctx.members = {
            call.kwargs["group_email"]: call.kwargs["member_emails"]
            for call in ctx.emit_group_membership.await_args_list
        }
        ctx.documents = {
            call.args[0].external_id: call.args[0].permissions
            for call in ctx.emit.await_args_list
        }
        return ctx

    return run


async def test_record_is_for_its_owner_and_super_admins(hubspot, sync) -> None:
    hubspot.add_contact("1")
    hubspot.add_company("2")
    ctx = await sync()

    contact = ctx.documents["contacts:1"]
    assert not contact.public
    assert contact.users == ["ann@example.com"]
    assert contact.groups == [SUPER_ADMINS]
    assert ctx.documents["companies:2"].users == ["bob@example.com"]
    assert ctx.members == {SUPER_ADMINS: ["root@example.com"], USERS: []}


async def test_setting_opens_records_to_all_active_hubspot_users(hubspot, sync) -> None:
    hubspot.owners.append(hubspot.owner("gone", "gone@example.com", 5, archived=True))
    hubspot.users.append({"id": "5", "email": "gone@example.com", "superAdmin": False})
    hubspot.add_contact("1")
    ctx = await sync(users_view_all_records=True)
    permissions = ctx.documents["contacts:1"]
    assert not permissions.public
    assert permissions.groups == [SUPER_ADMINS, USERS]
    assert ctx.members[USERS] == [
        "ann@example.com",
        "bob@example.com",
        "carl@example.com",
        "root@example.com",
    ]

    # Off again, or anything but true.
    for value in (False, None, "false"):
        ctx = await sync(users_view_all_records=value)
        assert ctx.documents["contacts:1"].groups == [SUPER_ADMINS]
        assert ctx.members[USERS] == []


@pytest.mark.parametrize(
    "owner_id", [None, "", "unknown", "archived", "queue", "no-user"]
)
async def test_record_without_an_active_owner_is_for_super_admins(
    hubspot, sync, owner_id
) -> None:
    hubspot.owners += [
        hubspot.owner("archived", "ann@example.com", 2, archived=True),
        hubspot.owner("no-user", "salesforce@example.com", 99),
        hubspot.owner("queue", None),
    ]
    hubspot.add_contact("1")
    hubspot.objects["contacts"][0]["properties"]["hubspot_owner_id"] = owner_id
    permissions = (await sync()).documents["contacts:1"]
    assert not permissions.public
    assert permissions.users == []
    assert permissions.groups == [SUPER_ADMINS]


@pytest.mark.parametrize("directory", ["owners", "users"])
async def test_sync_fails_if_people_cannot_be_read(hubspot, sync, directory) -> None:
    hubspot.add_contact("1")
    hubspot.forbidden_types = {directory}
    ctx = await sync()
    assert not ctx.documents
    ctx.complete.assert_not_awaited()
    assert "crm.objects.owners.read" in ctx.fail.await_args.args[0]


async def test_deactivated_super_admins_are_left_out(hubspot, sync) -> None:
    hubspot.users.append({"id": "5", "email": "old@example.com", "superAdmin": True})
    ctx = await sync()
    assert ctx.members[SUPER_ADMINS] == ["root@example.com"]


async def test_sync_fails_without_super_admins(hubspot, sync) -> None:
    hubspot.add_contact("1")
    hubspot.owners = []
    ctx = await sync()
    assert not ctx.documents
    ctx.fail.assert_awaited_once()
