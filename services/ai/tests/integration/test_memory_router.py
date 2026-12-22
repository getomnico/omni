"""Integration tests for the /memories endpoints against ParadeDB."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from ulid import ULID

from db import UsersRepository
from db.memories import MemoriesRepository
from memory.builtin import PostgresMemoryProvider
from routers.memory import router

pytestmark = pytest.mark.integration


async def _create_user(db_pool) -> str:
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Memory User",
    )
    return user.id


@pytest.fixture
async def client(db_pool):
    app = FastAPI()
    app.include_router(router)
    app.state.memory_provider = PostgresMemoryProvider(MemoriesRepository(pool=db_pool))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


@pytest.fixture
async def headers(db_pool) -> dict[str, str]:
    return {"x-user-id": await _create_user(db_pool)}


def _entry(subject: str, content: str = "Body", kind: str = "note") -> dict[str, str]:
    return {"subject": subject, "content": content, "kind": kind}


async def _create(client, headers, body) -> str:
    response = await client.post("/memories", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_create_marks_the_entry_as_written_by_the_user(client, headers):
    memory_id = await _create(client, headers, _entry("Tone", "Short", "core"))

    body = (await client.get(f"/memories/{memory_id}", headers=headers)).json()

    assert body["source"] == "user"
    assert body["kind"] == "core"
    assert body["scope"] == "user"


async def test_create_does_not_replace_an_entry_with_the_same_subject(client, headers):
    memory_id = await _create(client, headers, _entry("Tone", "Short"))

    response = await client.post(
        "/memories", json=_entry("tone", "Long"), headers=headers
    )

    assert response.status_code == 409
    current = (await client.get(f"/memories/{memory_id}", headers=headers)).json()
    assert current["content"] == "Short"


async def test_list_filters_by_kind_and_text_and_pages(client, headers):
    await _create(client, headers, _entry("Editor", "Uses Vim", "core"))
    await _create(client, headers, _entry("Deploys", "Fridays are frozen"))
    await _create(client, headers, _entry("Standup", "Every Monday"))

    async def subjects(**params) -> tuple[set[str], bool]:
        body = (await client.get("/memories", params=params, headers=headers)).json()
        return {m["subject"] for m in body["memories"]}, body["has_more"]

    assert await subjects(kind="core") == ({"Editor"}, False)
    assert await subjects(q="FRIDAY") == ({"Deploys"}, False)
    assert await subjects(q="100%") == (set(), False)
    page, has_more = await subjects(kind="note", limit=1)
    assert len(page) == 1 and has_more


async def test_project_entries_are_listed_and_deleted_by_project(
    client, headers, db_pool
):
    project_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Apollo')",
        project_id,
        headers["x-user-id"],
    )
    await _create(client, headers, _entry("Mine"))
    await _create(client, headers, {**_entry("Theirs"), "project_id": project_id})

    body = (
        await client.get(
            "/memories", params={"project_id": project_id}, headers=headers
        )
    ).json()
    assert [m["subject"] for m in body["memories"]] == ["Theirs"]

    deleted = await client.delete(
        "/memories", params={"project_id": project_id}, headers=headers
    )
    assert deleted.json() == {"deleted": 1}
    remaining = (await client.get("/memories", headers=headers)).json()["memories"]
    assert [m["subject"] for m in remaining] == ["Mine"]


async def test_update_keeps_history_that_can_be_restored(client, headers):
    memory_id = await _create(client, headers, _entry("Tone", "Short"))
    updated = await client.put(
        f"/memories/{memory_id}", json=_entry("Tone", "Long"), headers=headers
    )
    assert updated.status_code == 200

    revisions = (
        await client.get(f"/memories/{memory_id}/revisions", headers=headers)
    ).json()["revisions"]
    assert [r["content"] for r in revisions] == ["Short"]

    restored = await client.post(
        f"/memories/{memory_id}/revisions/{revisions[0]['id']}/restore",
        headers=headers,
    )
    assert restored.json()["content"] == "Short"


async def test_another_user_cannot_read_or_change_an_entry(client, headers, db_pool):
    memory_id = await _create(client, headers, _entry("Secret"))
    other = {"x-user-id": await _create_user(db_pool)}

    for response in (
        await client.get(f"/memories/{memory_id}", headers=other),
        await client.put(
            f"/memories/{memory_id}", json=_entry("Secret", "Mine"), headers=other
        ),
        await client.delete(f"/memories/{memory_id}", headers=other),
    ):
        assert response.status_code == 404
    assert (await client.get("/memories", headers=other)).json()["memories"] == []


async def test_requests_without_a_user_are_rejected(client):
    assert (await client.get("/memories")).status_code == 401
