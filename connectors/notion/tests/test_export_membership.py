"""Integration tests: workspace membership for the Notion CSV export."""

import httpx
import pytest
from notion_connector import NotionConnector

from .test_actions import _source

pytestmark = pytest.mark.integration

DS_ID = "ds-00000000-0000-0000-0000-000000000def"
ROW_ID = "pg-00000000-0000-0000-0000-000000000201"
ROW_TITLE = "Quarterly plan"


@pytest.fixture
def workspace(mock_notion_api, source_id):
    """One exportable data source in a workspace whose only member is Alice."""
    mock_notion_api.add_user("user-001", "Alice", email="Alice@Example.com")
    mock_notion_api.add_user("bot-001", "My Bot", user_type="bot")
    mock_notion_api.add_data_source(
        DS_ID,
        "Projects",
        {"Name": {"id": "title", "name": "Name", "type": "title", "title": {}}},
    )
    mock_notion_api.add_data_source_entry(
        DS_ID,
        ROW_ID,
        ROW_TITLE,
        {
            "Name": {
                "id": "title",
                "type": "title",
                "title": [
                    {
                        "type": "text",
                        "text": {"content": ROW_TITLE},
                        "plain_text": ROW_TITLE,
                    }
                ],
            }
        },
        [],
    )
    return mock_notion_api


async def _export(
    cm_client: httpx.AsyncClient, source_id: str, user_id: str
) -> httpx.Response:
    return await cm_client.post(
        "/action",
        json={
            "source_id": source_id,
            "user_id": user_id,
            "action": "export_data_source_csv",
            "params": {"data_source_id": DS_ID},
        },
    )


async def test_workspace_member_can_export(
    workspace, seed, source_id, cm_client: httpx.AsyncClient
):
    user_id = await seed.create_user(email="alice@example.com")

    response = await _export(cm_client, source_id, user_id)

    assert response.status_code == 200, response.text
    assert ROW_TITLE in response.text


async def test_non_member_cannot_export(
    workspace, seed, source_id, cm_client: httpx.AsyncClient
):
    user_id = await seed.create_user(email=f"outsider-{source_id}@example.com")

    response = await _export(cm_client, source_id, user_id)

    assert response.status_code == 403, response.text
    assert ROW_TITLE not in response.text


async def test_export_refused_when_members_cannot_be_listed(
    workspace, seed, source_id, cm_client: httpx.AsyncClient
):
    user_id = await seed.create_user(email=f"carol-{source_id}@example.com")
    workspace.should_forbid_users = True

    response = await _export(cm_client, source_id, user_id)

    assert response.status_code == 403, response.text
    assert ROW_TITLE not in response.text


async def test_export_refused_without_a_caller(workspace, mock_notion_server):
    response = await NotionConnector().execute_action(
        "export_data_source_csv",
        {"data_source_id": DS_ID},
        {"token": "test-token"},
        source=_source(mock_notion_server),
    )

    assert response.status_code == 403
    assert ROW_TITLE not in response.body.decode()
