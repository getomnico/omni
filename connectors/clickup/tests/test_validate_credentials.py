"""Integration tests: the token check that the setup screen runs."""

import httpx
import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("fails_auth", [False, True])
async def test_validate_credentials(
    harness, seed, source_id, mock_clickup_api, cm_client: httpx.AsyncClient, fails_auth
):
    mock_clickup_api.add_workspace("team_1", "Test Workspace")
    mock_clickup_api.should_fail_auth = fails_auth
    admin = await seed.create_user()
    await harness.db_pool.execute(
        "UPDATE users SET role = 'admin' WHERE id = $1", admin
    )

    try:
        resp = await cm_client.post(
            "/action",
            json={
                "source_id": source_id,
                "action": "validate_credentials",
                "params": {},
                "user_id": admin,
            },
        )
    finally:
        mock_clickup_api.should_fail_auth = False

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"authenticated": not fails_auth}
