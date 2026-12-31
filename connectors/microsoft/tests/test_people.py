"""Integration tests: the Entra user directory is published as person events."""

from typing import Any

import httpx
import pytest

from omni_connector.testing import get_events, wait_for_sync

pytestmark = pytest.mark.integration


def _user(user_id: str, mail: str | None, **fields: Any) -> dict[str, Any]:
    return {
        "id": user_id,
        "accountEnabled": True,
        "mail": mail,
        "userPrincipalName": mail,
        "displayName": user_id,
        **fields,
    }


async def _sync(
    harness, cm_client: httpx.AsyncClient, source_id: str, sync_type: str
) -> list[dict[str, Any]]:
    """Run one sync and return the person events it added."""
    seen = {e["id"] for e in await get_events(harness.db_pool, source_id)}
    resp = await cm_client.post(
        "/sync", json={"source_id": source_id, "sync_mode": sync_type}
    )
    assert resp.status_code == 200, resp.text
    row = await wait_for_sync(harness.db_pool, resp.json()["sync_run_id"], timeout=60)
    assert row["status"] == "completed", row.get("error_message")
    return [
        e["payload"]
        for e in await get_events(harness.db_pool, source_id)
        if e["id"] not in seen and e["event_type"].startswith("person_")
    ]


def _synced(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        e["person"]["email"]: {k: v for k, v in e["person"].items() if v is not None}
        for e in events
        if e["type"] == "person_sync"
    }


def _deleted(events: list[dict[str, Any]]) -> set[str]:
    return {e["email"] for e in events if e["type"] == "person_deleted"}


async def test_people_sync(
    harness, onedrive_source_id, mock_graph_api, cm_client: httpx.AsyncClient
):
    mock_graph_api.add_user(
        _user(
            "u-ada",
            "Ada@contoso.com",
            displayName="Ada Lovelace",
            givenName="Ada",
            surname="Lovelace",
            jobTitle="Engineer",
            department="Platform",
            companyName="Contoso",
            officeLocation="London",
            employeeId="E42",
            employeeType="Employee",
            employeeOrgData={"division": "R&D", "costCenter": "CC-7"},
            manager={"@odata.type": "#microsoft.graph.user", "id": "u-grace"},
        )
    )
    mock_graph_api.add_user(_user("u-grace", "grace@contoso.com", department=""))
    mock_graph_api.add_user(
        _user("u-off", "off@contoso.com", accountEnabled=False),
    )
    mock_graph_api.add_user(
        _user("u-upn", None, userPrincipalName="upn.only@contoso.com")
    )
    mock_graph_api.add_user(
        _user(
            "u-guest",
            None,
            userPrincipalName="x_other.com#EXT#@contoso.onmicrosoft.com",
        )
    )

    first = await _sync(harness, cm_client, onedrive_source_id, "full")

    people = _synced(first)
    assert set(people) == {
        "ada@contoso.com",
        "grace@contoso.com",
        "upn.only@contoso.com",
    }
    assert people["ada@contoso.com"] == {
        "external_id": "u-ada",
        "email": "ada@contoso.com",
        "display_name": "Ada Lovelace",
        "given_name": "Ada",
        "surname": "Lovelace",
        "job_title": "Engineer",
        "department": "Platform",
        "division": "R&D",
        "company_name": "Contoso",
        "office_location": "London",
        "employee_id": "E42",
        "employee_type": "Employee",
        "cost_center": "CC-7",
        "manager_external_id": "u-grace",
        "directory_tier": "identity_provider",
    }
    assert "department" not in people["grace@contoso.com"]
    assert _deleted(first) == {"off@contoso.com"}

    # Next run: Grace is removed, Ada changes title, the others are unchanged.
    mock_graph_api.users[:] = [u for u in mock_graph_api.users if u["id"] != "u-grace"]
    mock_graph_api.users[0]["jobTitle"] = "Staff Engineer"

    second = await _sync(harness, cm_client, onedrive_source_id, "incremental")

    assert _deleted(second) == {"grace@contoso.com"}
    assert set(_synced(second)) == {"ada@contoso.com"}
    assert _synced(second)["ada@contoso.com"]["job_title"] == "Staff Engineer"

    # Disabling and renaming both retire the old email.
    by_id = {u["id"]: u for u in mock_graph_api.users}
    by_id["u-ada"]["accountEnabled"] = False
    by_id["u-upn"]["mail"] = "renamed@contoso.com"

    third = await _sync(harness, cm_client, onedrive_source_id, "incremental")

    assert _deleted(third) == {"ada@contoso.com", "upn.only@contoso.com"}
    assert set(_synced(third)) == {"renamed@contoso.com"}
