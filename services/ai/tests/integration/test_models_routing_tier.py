import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from ulid import ULID

import db.connection
from provider_cache import ProviderCache
from routers.model_providers import router
from routing import load_tier_list

pytestmark = pytest.mark.integration


async def test_models_api_reports_tier_source_and_list_version(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    provider_id = str(ULID())
    listed_id, unrated_id = str(ULID()), str(ULID())

    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO model_providers (id, name, provider_type, config) "
            "VALUES ($1, 'tier test provider', 'anthropic', '{}'::jsonb)",
            provider_id,
        )
        await conn.executemany(
            "INSERT INTO models (id, model_provider_id, model_id, display_name) "
            "VALUES ($1, $2, $3, $3)",
            [
                (listed_id, provider_id, "claude-haiku-4-5-20251001"),
                (unrated_id, provider_id, "in-house-model"),
            ],
        )

    app = FastAPI()
    app.state.provider_cache = ProviderCache()
    app.include_router(router)

    async def fetch_models() -> dict[str, dict]:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/models")
        assert response.status_code == 200
        return {m["id"]: m for m in response.json()}

    try:
        models = await fetch_models()
        assert models[listed_id]["routingTier"] == "low"
        assert models[listed_id]["routingTierSource"] == "list"
        assert models[listed_id]["tierListVersion"] == load_tier_list().version
        assert models[unrated_id]["routingTier"] is None
        assert models[unrated_id]["routingTierSource"] == "unrated"

        async with db_pool.acquire() as conn:
            await conn.execute(
                "UPDATE models SET routing_tier_override = 'high' WHERE id = $1",
                unrated_id,
            )
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    "UPDATE models SET routing_tier_override = 'huge' WHERE id = $1",
                    unrated_id,
                )

        overridden = (await fetch_models())[unrated_id]
        assert overridden["routingTier"] == "high"
        assert overridden["routingTierSource"] == "override"
    finally:
        async with db_pool.acquire() as conn:
            await conn.execute("DELETE FROM model_providers WHERE id = $1", provider_id)
