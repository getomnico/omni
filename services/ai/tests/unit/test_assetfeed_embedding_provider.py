from __future__ import annotations

import pytest

from embeddings.registry import embedding_providers
from provider_registry import ProviderConfig

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_assetfeed_spec_builds_openai_provider_with_defaults():
    import embeddings.assetfeed  # noqa: F401

    spec = embedding_providers.get("assetfeed")
    assert spec.maintainer is not None and spec.maintainer.contact
    assert len(spec.description) <= 140

    provider = spec.factory(ProviderConfig({"apiKey": "af-test"}))
    try:
        assert provider.model == "assetfeed/assetfeed-embed-v1.3"
        assert provider.dimensions == 768
        assert provider.client.embeddings_url == "https://api.assetfeed.com/api/v1/models/embeddings"
    finally:
        await provider.client.close()
