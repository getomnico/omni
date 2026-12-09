from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from embeddings import embedding_providers
from embeddings.openai import OpenAIEmbeddingProvider
from provider_registry import (
    FieldType,
    ProviderConfigError,
    ProviderField,
    ProviderKind,
    ProviderMaintainer,
    ProviderRegistry,
    ProviderSpec,
    ProviderTier,
)
from routers.provider_catalog import router
from web_providers.registry import web_fetch_providers, web_search_providers

pytestmark = pytest.mark.unit

ALL_REGISTRIES = [web_search_providers, web_fetch_providers, embedding_providers]


def _spec(**overrides) -> ProviderSpec[str]:
    values = {
        "provider_type": "acme",
        "label": "Acme",
        "description": "Search results from the Acme index.",
        "factory": lambda config: config.require_str("apiKey"),
        "fields": (
            ProviderField(key="apiKey", label="API Key", type=FieldType.SECRET, required=True),
        ),
    }
    values.update(overrides)
    return ProviderSpec(**values)


@pytest.mark.parametrize("registry", ALL_REGISTRIES, ids=lambda r: r.kind.value)
def test_builtin_providers_are_registered_and_valid(registry):
    specs = registry.specs()
    assert specs
    for spec in specs:
        spec.validate()


def test_existing_provider_types_stay_registered():
    assert {s.provider_type for s in web_search_providers.specs()} >= {
        "exa",
        "serper",
        "brave",
        "keenable",
    }
    assert {s.provider_type for s in web_fetch_providers.specs()} >= {"exa", "firecrawl"}
    assert {s.provider_type for s in embedding_providers.specs()} >= {
        "local",
        "jina",
        "openai",
        "cohere",
        "bedrock",
    }


def test_community_provider_needs_maintainer_and_cannot_be_featured():
    with pytest.raises(ValueError, match="maintainer"):
        _spec(tier=ProviderTier.COMMUNITY).validate()
    with pytest.raises(ValueError, match="featured"):
        _spec(
            tier=ProviderTier.COMMUNITY,
            maintainer=ProviderMaintainer(name="Acme", contact="https://github.com/acme"),
            featured=True,
        ).validate()


def test_description_rejects_links_and_long_copy():
    with pytest.raises(ValueError, match="links"):
        _spec(description="Sign up at https://acme.example for free credits.").validate()
    with pytest.raises(ValueError, match="description"):
        _spec(description="x" * 141).validate()


def test_duplicate_registration_fails():
    registry: ProviderRegistry[str] = ProviderRegistry(ProviderKind.WEB_SEARCH)
    registry.register(_spec())
    with pytest.raises(ValueError, match="already registered"):
        registry.register(_spec())


def test_featured_core_providers_sort_first():
    registry: ProviderRegistry[str] = ProviderRegistry(ProviderKind.WEB_SEARCH)
    registry.register(
        _spec(
            provider_type="community_one",
            label="Aardvark",
            tier=ProviderTier.COMMUNITY,
            maintainer=ProviderMaintainer(name="A", contact="a@example.com"),
        )
    )
    registry.register(_spec(provider_type="core_plain", label="Bee"))
    registry.register(_spec(provider_type="core_featured", label="Zebra", featured=True))
    assert [s.provider_type for s in registry.specs()] == [
        "core_featured",
        "core_plain",
        "community_one",
    ]


def test_normalize_config_keeps_existing_secret_on_edit_and_drops_unknown_keys():
    spec = _spec(
        fields=(
            ProviderField(key="apiKey", label="API Key", type=FieldType.SECRET, required=True),
            ProviderField(key="baseUrl", label="Base URL", type=FieldType.URL),
            ProviderField(key="dimensions", label="Dimensions", type=FieldType.NUMBER),
        )
    )
    config = spec.normalize_config(
        {"apiKey": "", "baseUrl": " https://x.example ", "dimensions": "256", "extra": "nope"},
        existing={"apiKey": "stored"},
    )
    assert config == {"apiKey": "stored", "baseUrl": "https://x.example", "dimensions": 256}

    with pytest.raises(ProviderConfigError, match="API Key"):
        spec.normalize_config({"apiKey": ""})
    with pytest.raises(ProviderConfigError, match="http"):
        spec.normalize_config({"apiKey": "k", "baseUrl": "ftp://x"})
    with pytest.raises(ProviderConfigError, match="positive"):
        spec.normalize_config({"apiKey": "k", "dimensions": "0"})


@pytest.mark.asyncio
async def test_embedding_defaults_apply_when_building():
    provider = embedding_providers.create("local", {"model": "m", "apiUrl": "http://emb:8001/v1"})
    try:
        assert isinstance(provider, OpenAIEmbeddingProvider)
        assert provider.max_model_len == 8192
    finally:
        await provider.client.close()


def test_unknown_provider_type_fails():
    with pytest.raises(ProviderConfigError, match="Unknown"):
        web_search_providers.create("nope", {"apiKey": "k"})


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_catalog_lists_specs_without_factories():
    response = _client().get("/provider-catalog/web_search")
    assert response.status_code == 200
    body = response.json()
    keenable = next(p for p in body if p["provider_type"] == "keenable")
    assert keenable["tier"] == "community"
    assert keenable["maintainer"]["name"] == "Keenable"
    assert [f["key"] for f in keenable["fields"]] == ["apiKey", "baseUrl"]
    assert "factory" not in keenable


def test_catalog_rejects_unknown_kind_and_type():
    client = _client()
    assert client.get("/provider-catalog/nope").status_code == 422
    response = client.post("/provider-catalog/web_search/nope/validate", json={"config": {}})
    assert response.status_code == 404


def test_validate_returns_normalized_config_or_error():
    client = _client()
    ok = client.post(
        "/provider-catalog/web_search/exa/validate",
        json={"config": {"apiKey": "", "baseUrl": None}, "existing_config": {"apiKey": "old"}},
    ).json()
    assert ok == {"ok": True, "error": None, "config": {"apiKey": "old", "baseUrl": None}}

    bad = client.post("/provider-catalog/web_search/exa/validate", json={"config": {}}).json()
    assert bad["ok"] is False
    assert "API Key" in bad["error"]
