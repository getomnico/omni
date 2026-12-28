from __future__ import annotations

from provider_registry import (
    FieldType,
    ProviderField,
    ProviderMaintainer,
    ProviderSpec,
    ProviderTier,
)

from .openai import OpenAIEmbeddingProvider
from .registry import api_key_field, embedding_providers, model_field

ASSETFEED_BASE_URL = "https://api.assetfeed.com/api/v1/models"
ASSETFEED_MODEL = "assetfeed/assetfeed-embed-v1.3"
ASSETFEED_DEFAULT_DIMENSIONS = 768
# The API truncates documents at 1024 tokens, so chunk to that size.
ASSETFEED_MAX_MODEL_LEN = 1024

embedding_providers.register(
    ProviderSpec(
        provider_type="assetfeed",
        label="AssetFeed",
        description="Embedding model from the AssetFeed API (OpenAI-compatible), 768, 512 or 256 dimensions.",
        fields=(
            model_field(ASSETFEED_MODEL),
            api_key_field(),
            ProviderField(
                key="dimensions",
                label="Dimensions",
                type=FieldType.NUMBER,
                default=ASSETFEED_DEFAULT_DIMENSIONS,
                placeholder=str(ASSETFEED_DEFAULT_DIMENSIONS),
                help="768, 512 or 256",
            ),
        ),
        tier=ProviderTier.COMMUNITY,
        maintainer=ProviderMaintainer(name="AssetFeed", contact="support@assetfeed.com"),
        docs_url="https://assetfeed.com/models/embeddings/api",
        factory=lambda config: OpenAIEmbeddingProvider(
            api_key=config.require_str("apiKey"),
            model=config.optional_str("model") or ASSETFEED_MODEL,
            base_url=ASSETFEED_BASE_URL,
            dimensions=config.optional_int("dimensions") or ASSETFEED_DEFAULT_DIMENSIONS,
            max_model_len=ASSETFEED_MAX_MODEL_LEN,
        ),
    )
)
