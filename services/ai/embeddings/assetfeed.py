from .openai import OpenAIEmbeddingClient, OpenAIEmbeddingProvider

ASSETFEED_BASE_URL = "https://api.assetfeed.com/api/v1/models"
ASSETFEED_MODEL = "assetfeed/assetfeed-embed-v1"
ASSETFEED_MAX_BATCH_SIZE = 64
INPUT_TYPE_MAP = {"query": "query", "passage": "document"}


class AssetFeedEmbeddingClient(OpenAIEmbeddingClient):
    """OpenAI-format client for the AssetFeed embeddings endpoint (64 inputs per request)."""

    max_batch_size = ASSETFEED_MAX_BATCH_SIZE
    extra_headers = {"User-Agent": "omni-ai/assetfeed-embeddings"}


class AssetFeedEmbeddingProvider(OpenAIEmbeddingProvider):
    """Provider for the AssetFeed embeddings API (https://assetfeed.com/models/embeddings)."""

    client_class = AssetFeedEmbeddingClient

    async def _embed(self, texts: list[str], task: str) -> list[list[float]]:
        input_type = INPUT_TYPE_MAP.get(task, "document")
        return await self.client.generate_embeddings(
            texts, extra_payload={"input_type": input_type}
        )
