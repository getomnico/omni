"""The settings tools against a real database: what they say, and to whom."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

import db.connection
from db.models import UserConfiguration
from tests.helpers import create_test_user
from tools.registry import ToolContext, ToolResult
from tools.settings_handler import SettingsToolHandler

pytestmark = pytest.mark.integration

NOON = datetime(2026, 3, 2, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def pool(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    monkeypatch.setenv("APP_URL", "https://omni.example.com/")


@pytest.fixture
async def user_id(db_pool) -> str:
    return (await create_test_user(db_pool))[0]


async def add_source(
    db_pool, owner: str, *, scope: str = "org", is_active: bool = True, **config
) -> str:
    source_id = str(ULID())
    await db_pool.execute(
        """
        INSERT INTO sources
            (id, name, source_type, created_by, scope, config, sync_interval_seconds,
             is_active)
        VALUES ($1, $2, 'notion', $3, $4, $5::jsonb, 3600, $6)
        """,
        source_id,
        f"Notion {source_id}",
        owner,
        scope,
        json.dumps(config),
        is_active,
    )
    return source_id


async def add_run(
    db_pool,
    source_id: str,
    status: str,
    started: datetime,
    *,
    trigger: str = "scheduled",
    error: str | None = None,
    sync_type: str = "incremental",
) -> None:
    await db_pool.execute(
        """
        INSERT INTO sync_runs
            (id, source_id, sync_type, trigger_type, status, started_at, completed_at,
             documents_scanned, error_message)
        VALUES ($1, $2, $8, $3, $4, $5, $6, 7, $7)
        """,
        str(ULID()),
        source_id,
        trigger,
        status,
        started,
        None if status == "running" else started + timedelta(minutes=3),
        error,
        sync_type,
    )


async def add_event(db_pool, source_id: str, status: str, error: str | None) -> None:
    await db_pool.execute(
        """
        INSERT INTO connector_events_queue
            (id, sync_run_id, source_id, event_type, payload, status, error_message)
        VALUES ($1, $2, $3, 'document_created', '{}', $4, $5)
        """,
        str(ULID()),
        str(ULID()),
        source_id,
        status,
        error,
    )


async def call(
    tool: str,
    tool_input: dict,
    user_id: str,
    *,
    is_admin: bool,
    running: set[str] | None = None,
) -> ToolResult:
    return await SettingsToolHandler(
        is_admin=is_admin, running_source_types=running
    ).execute(
        tool,
        tool_input,
        ToolContext(
            chat_id="c",
            user_id=user_id,
            user_configuration=UserConfiguration(timezone="Europe/Berlin"),
        ),
    )


def answer(result: ToolResult) -> dict:
    assert not result.is_error, result.content
    return json.loads(result.content[0]["text"])


async def test_history_shows_why_a_source_is_behind(db_pool, user_id):
    source = await add_source(db_pool, user_id, api_token="s3cr3t-config")
    await add_run(db_pool, source, "completed", NOON)
    for hours in (1, 2):
        await add_run(
            db_pool,
            source,
            "failed",
            NOON + timedelta(hours=hours),
            error="401 from https://api.notion.com/?token=s3cr3t-url",
        )
    await add_run(
        db_pool, source, "failed", NOON + timedelta(hours=3), trigger="manual"
    )
    await add_event(db_pool, source, "pending", None)
    for _ in range(2):
        await add_event(db_pool, source, "dead_letter", "Document is too large")

    result = await call(
        "get_sync_history",
        {"source_id": source, "limit": 2},
        user_id,
        is_admin=True,
        running=set(),
    )

    history = answer(result)
    assert "s3cr3t" not in result.content[0]["text"]
    assert history["source"]["last_success"] == "2026-03-02 13:03 CET"
    assert history["source"]["last_run_status"] == "failed"
    assert history["source"]["connector_running"] is False
    # The run the user started doesn't hold back automatic syncs.
    assert history["failed_or_cancelled_in_a_row"] == 2
    assert [run["started_by"] for run in history["runs"]] == ["manual", "scheduled"]
    assert history["runs"][1]["error"].startswith("401 from")
    assert history["items_waiting"] == 1
    [problem] = history["indexing_problems"]
    assert (problem["error"], problem["items"], problem["will_retry"]) == (
        "Document is too large",
        2,
        False,
    )
    assert history["page"] == ("https://omni.example.com/admin/settings/integrations")


async def test_every_failure_since_the_last_success_counts(db_pool, user_id):
    source = await add_source(db_pool, user_id)
    await add_run(db_pool, source, "failed", NOON - timedelta(hours=1))
    await add_run(db_pool, source, "completed", NOON)
    for hours in range(1, 41):
        started = NOON + timedelta(hours=hours)
        await add_run(db_pool, source, "failed", started)
        await add_run(db_pool, source, "cancelled", started, sync_type="realtime")

    history = answer(
        await call("get_sync_history", {"source_id": source}, user_id, is_admin=True)
    )

    assert history["failed_or_cancelled_in_a_row"] == 40
    assert len(history["runs"]) == 10


async def test_users_only_reach_their_own_sources(db_pool, user_id):
    other, _ = await create_test_user(db_pool, "other")
    org = await add_source(db_pool, other)
    theirs = await add_source(db_pool, other, scope="user")
    own = await add_source(db_pool, user_id, scope="user")

    async def reachable(*, is_admin: bool) -> set[str]:
        return {
            source
            for source in (org, theirs, own)
            if not (
                await call(
                    "get_sync_history",
                    {"source_id": source},
                    user_id,
                    is_admin=is_admin,
                )
            ).is_error
        }

    assert await reachable(is_admin=False) == {own}
    # A personal connection stays private, also from admins.
    assert await reachable(is_admin=True) == {org, own}

    connections = answer(
        await call("get_settings", {"area": "connections"}, user_id, is_admin=False)
    )
    assert [source["id"] for source in connections["sources"]] == [own]


@pytest.mark.parametrize("area", ["sources", "models", "workspace"])
async def test_organization_settings_are_for_admins(user_id, area):
    refused = await call("get_settings", {"area": area}, user_id, is_admin=False)
    assert refused.is_error
    allowed = answer(await call("get_settings", {"area": area}, user_id, is_admin=True))
    assert allowed["pages"]["Users"].endswith("/admin/settings/user-management")


async def test_source_list_shows_its_state_without_its_config(db_pool, user_id):
    source = await add_source(db_pool, user_id, read_only=False, api_token="s3cr3t")
    tools_only = await add_source(db_pool, user_id, sync_enabled=False)
    never_started = await add_source(db_pool, user_id, is_active=False)
    paused = await add_source(db_pool, user_id, is_active=False)
    await add_run(db_pool, source, "running", NOON)
    await add_run(db_pool, paused, "completed", NOON)
    result = await call("get_settings", {"area": "sources"}, user_id, is_admin=True)
    sources = {entry["id"]: entry for entry in answer(result)["sources"]}
    assert "s3cr3t" not in result.content[0]["text"]
    assert sources[source]["allows_write_tools"] is True
    assert sources[source]["status"] == "on"
    assert sources[source]["last_run_status"] == "running"
    assert sources[source]["last_success"] is None
    assert "doesn't sync" in sources[tools_only]["status"]
    assert sources[never_started]["status"] == "not started"
    assert sources[paused]["status"] == "paused"
    assert sources[tools_only]["allows_write_tools"] is False


async def test_mcp_server_needs_user_sign_in_for_write_tools(db_pool, user_id):
    url = "https://mcp.example.com/mcp"
    source = await add_source(db_pool, user_id, read_only=False, endpoint_url=url)
    for auth_type, check, allowed in [
        ("bearer_token", {"endpoint_url": url, "offered": True}, False),
        (None, {"endpoint_url": url, "offered": True}, False),
        ("oauth", {"endpoint_url": url, "offered": True}, True),
        ("bearer_token", {"endpoint_url": url, "offered": False}, True),
        (
            "bearer_token",
            {"endpoint_url": "https://old.example", "offered": True},
            True,
        ),
        ("bearer_token", None, True),
    ]:
        await db_pool.execute(
            """
            UPDATE sources
            SET integration_type = 'remote_mcp', connector_state = $2::jsonb,
                config = config || $3::jsonb
            WHERE id = $1
            """,
            source,
            json.dumps({"oauth_check": check}) if check else None,
            json.dumps({"auth_type": auth_type}),
        )
        result = await call("get_settings", {"area": "sources"}, user_id, is_admin=True)
        sources = {entry["id"]: entry for entry in answer(result)["sources"]}
        assert sources[source]["allows_write_tools"] is allowed, (auth_type, check)
    await db_pool.execute("DELETE FROM sources WHERE id = $1", source)


async def test_personal_settings(user_id):
    personal = answer(
        await call("get_settings", {"area": "personal"}, user_id, is_admin=False)
    )
    assert personal["time_zone"] == "Europe/Berlin"
    assert "Users" not in personal["pages"]
