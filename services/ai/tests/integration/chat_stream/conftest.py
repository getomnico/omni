"""Fixtures for the chat stream integration tests."""

from __future__ import annotations

import asyncio
import asyncpg
import pytest
from ulid import ULID
import db.connection
from db import ChatsRepository, MessagesRepository, UsersRepository
from services.chat_memories import pinned_memories_key
from streaming.run import (
    cancel_key,
    run_lock_key,
    steering_dedupe_key,
    steering_queue_key,
    stream_key,
)
from tests.integration.chat_stream.support import (
    _FAST_HEARTBEAT_MS,
    _FAST_LOCK_TTL,
    _FAST_TTL,
)


@pytest.fixture
def _patch_timing(monkeypatch):
    """Shrink all timing constants so consumers/producers fail fast."""
    monkeypatch.setattr("streaming.run._RUN_LOCK_TTL", _FAST_LOCK_TTL)
    monkeypatch.setattr("routers.chat._RUN_LOCK_TTL", _FAST_LOCK_TTL)
    monkeypatch.setattr("streaming.run._STREAM_HEARTBEAT_MS", _FAST_HEARTBEAT_MS)
    monkeypatch.setattr("streaming.run._STREAM_TTL", _FAST_TTL)
    # _CANCEL_CHECK_INTERVAL_SECONDS and _RUN_LOCK_TTL are imported by name
    # in multiple modules; patch each local binding so monkeypatched values
    # take effect everywhere.
    monkeypatch.setattr("streaming.run._CANCEL_CHECK_INTERVAL_SECONDS", 0.5)
    monkeypatch.setattr("streaming.generate._CANCEL_CHECK_INTERVAL_SECONDS", 0.5)


@pytest.fixture
def _patch_db_pool(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)


@pytest.fixture
def _patch_chat_config(monkeypatch):
    monkeypatch.setattr("routers.chat.CONNECTOR_MANAGER_URL", "http://127.0.0.1:1")
    monkeypatch.setattr("routers.chat.SANDBOX_URL", "")
    monkeypatch.setenv("SEARCHER_URL", "http://127.0.0.1:1")


@pytest.fixture
async def seeded_chat(
    db_pool, _patch_db_pool, _patch_chat_config, _patch_timing
) -> tuple[str, str, str]:
    """Create a user, model, chat, and first user message.

    Returns ``(chat_id, user_id, model_id)``.  Cleans up DB rows on teardown.
    """
    users_repo = UsersRepository()
    user = await users_repo.create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Stream Test User",
    )

    async with db_pool.acquire() as conn:
        provider_id = str(ULID())
        await conn.execute(
            "INSERT INTO model_providers (id, name, provider_type, config) VALUES ($1, $2, $3, $4)",
            provider_id,
            "Stream Test Provider",
            "anthropic",
            "{}",
        )
        model_id = str(ULID())
        await conn.execute(
            "INSERT INTO models (id, model_provider_id, model_id, display_name, is_default) VALUES ($1, $2, $3, $4, $5)",
            model_id,
            provider_id,
            "stream-test-model",
            "Stream Test Model",
            False,
        )

    chat = await ChatsRepository().create(user_id=user.id, model_id=model_id)
    chat_id = chat.id

    await MessagesRepository().create(
        chat_id,
        {"role": "user", "content": "Hello"},
    )

    try:
        yield (chat_id, user.id, model_id)
    finally:
        # Usage persistence is fire-and-forget (asyncio task): the row can
        # land a moment after the run ends, racing this delete. Retry the
        # delete briefly until the usage row shows up and is removed.
        for _ in range(50):
            async with db_pool.acquire() as conn:
                try:
                    await conn.execute(
                        "DELETE FROM token_usage_events WHERE chat_id = $1", chat_id
                    )
                    await conn.execute(
                        "DELETE FROM chat_messages WHERE chat_id = $1", chat_id
                    )
                    await conn.execute("DELETE FROM chats WHERE id = $1", chat_id)
                    break
                except asyncpg.ForeignKeyViolationError:
                    await asyncio.sleep(0.1)
        async with db_pool.acquire() as conn:
            await conn.execute("DELETE FROM models WHERE id = $1", model_id)
            await conn.execute("DELETE FROM model_providers WHERE id = $1", provider_id)
        async with db_pool.acquire() as conn:
            await conn.execute("DELETE FROM users WHERE id = $1", user.id)


@pytest.fixture
async def redis_keys(redis_client) -> None:
    """Teardown-only: clean up chat lifecycle and steering keys after each test."""
    yield
    for pattern in (
        stream_key("*"),
        run_lock_key("*"),
        cancel_key("*"),
        steering_queue_key("*"),
        steering_dedupe_key("*"),
        pinned_memories_key("*"),
    ):
        cursor = 0
        while True:
            cursor, keys = await redis_client.scan(cursor, match=pattern, count=100)
            if keys:
                await redis_client.delete(*keys)
            if cursor == 0:
                break
