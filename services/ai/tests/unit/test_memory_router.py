"""The /memories routes only reach the signed-in user's entries."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from memory.types import Memory, MemoryKind, MemoryLocation, MemorySource, MemoryView
from routers import memory as memory_module
from state import AppState

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 22, tzinfo=UTC)
ALICE = {"x-user-id": "alice"}


def _entry(memory_id: str, user_id: str) -> Memory:
    return Memory(
        id=memory_id,
        user_id=user_id,
        location=MemoryLocation.user(),
        created_by=user_id,
        updated_by=user_id,
        kind=MemoryKind.NOTE,
        subject="Tea",
        content="Likes oolong",
        source=MemorySource.ASSISTANT,
        source_chat_id=None,
        expires_at=None,
        last_used_at=None,
        created_at=_NOW,
        updated_at=_NOW,
    )


class _FakeProvider:
    def __init__(self, entries: list[Memory]):
        self.entries = entries

    async def list_entries(self, user_id, location=None, kind=None, limit=50, offset=0):
        return [e for e in self.entries if e.user_id == user_id][offset:][:limit]

    async def delete(self, user_id: str, memory_id: str, view: MemoryView) -> bool:
        before = len(self.entries)
        self.entries = [
            e for e in self.entries if not (e.id == memory_id and e.user_id == user_id)
        ]
        return len(self.entries) < before

    async def delete_all(self, user_id: str, location) -> int:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e.user_id != user_id]
        return before - len(self.entries)


@pytest.fixture
def rebuild(monkeypatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(memory_module, "rebuild_memory_blocks", mock)
    return mock


@pytest.fixture
def provider() -> _FakeProvider:
    return _FakeProvider([_entry("m1", "alice"), _entry("m2", "bob")])


@pytest.fixture
def client(provider, rebuild) -> TestClient:
    app = FastAPI()
    app.include_router(memory_module.router)
    app.state = AppState(memory_provider=provider)
    return TestClient(app)


def test_every_route_needs_a_user(client):
    assert client.get("/memories").status_code == 401
    assert client.delete("/memories").status_code == 401
    assert client.delete("/memories/m1").status_code == 401


def test_list_returns_only_the_callers_entries(client):
    [entry] = client.get("/memories", headers=ALICE).json()["memories"]
    assert entry["id"] == "m1"
    assert entry["memory"] == "Tea: Likes oolong"


def test_delete_one_rejects_someone_elses_entry(client, provider, rebuild):
    assert client.delete("/memories/m2", headers=ALICE).status_code == 404
    assert len(provider.entries) == 2
    rebuild.assert_not_awaited()


def test_deleting_makes_chats_render_their_block_again(client, provider, rebuild):
    assert client.delete("/memories/m1", headers=ALICE).status_code == 200
    assert client.delete("/memories", headers=ALICE).status_code == 200
    assert [e.id for e in provider.entries] == ["m2"]
    assert [call.args for call in rebuild.await_args_list] == [("alice",), ("alice",)]
