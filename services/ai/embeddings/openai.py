import logging
import time
import httpx
import asyncio

from . import EmbeddingProvider, EmbeddingRequestError, Chunk
from .options import MAX_RETRY_DELAY, resolve_chunk_size
from .usage import EmbeddingUsage, input_tokens_from_response, record_embedding_usage
from outbound import outbound_client
from processing import Chunker
from provider_registry import ProviderSpec
from .registry import (
    DIMENSIONS_FIELD,
    MAX_MODEL_LEN_FIELD,
    api_key_field,
    api_url_field,
    embedding_providers,
    model_field,
)


logger = logging.getLogger(__name__)

OPENAI_MAX_BATCH_SIZE = 2048
OPENAI_MAX_TOKENS_PER_REQUEST = 300_000
OPENAI_MAX_RETRIES = 3
OPENAI_RETRY_DELAY = 1.0
CHARS_PER_TOKEN = 3


def estimated_tokens(text: str) -> int:
    """Upper bound on the tokens ``text`` costs an OpenAI embedding model.

    Byte-level BPE tokenizers cover at least one UTF-8 byte of the text with
    every token, so no text costs more tokens than it has bytes.
    """
    return len(text.encode("utf-8"))


def request_batches(texts: list[str]) -> list[list[str]]:
    """Group texts into requests within OpenAI's per-request input and token caps.

    A text that alone exceeds the token cap still gets a request of its own, so
    the API reports its per-input limit instead of the text being dropped.
    """
    batches: list[list[str]] = []
    batch: list[str] = []
    batch_tokens = 0
    for text in texts:
        tokens = estimated_tokens(text)
        if batch and (
            len(batch) >= OPENAI_MAX_BATCH_SIZE
            or batch_tokens + tokens > OPENAI_MAX_TOKENS_PER_REQUEST
        ):
            batches.append(batch)
            batch = []
            batch_tokens = 0
        batch.append(text)
        batch_tokens += tokens
    if batch:
        batches.append(batch)
    return batches


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """
    Provider for OpenAI Embeddings API.

    Works with:
    - OpenAI's API (https://api.openai.com/v1)
    - Any OpenAI-compatible embeddings endpoint serving local models
    """

    provider_type = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        dimensions: int | None = None,
        max_model_len: int | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.dimensions = dimensions
        self.max_model_len = max_model_len

        self.client = OpenAIEmbeddingClient(
            api_key=self.api_key,
            model=self.model,
            base_url=self.base_url,
            dimensions=self.dimensions,
        )

        logger.info(
            f"Initialized OpenAI embedding provider - model: {model}, base_url: {base_url}, max_model_len: {max_model_len}"
        )

    async def generate_embeddings(
        self,
        text: str,
        task: str,
        chunk_size: int | None,
        chunking_mode: str,
    ) -> list[Chunk]:
        """Generate embeddings using OpenAI-compatible API with chunking support."""
        with record_embedding_usage(self.provider_type, self.model, task) as usage:
            return await self._generate_embeddings(
                text, chunk_size, chunking_mode, usage
            )

    def get_model_name(self) -> str:
        """Get the name of the model being used."""
        return self.model

    async def _generate_embeddings(
        self,
        text: str,
        chunk_size: int | None,
        chunking_mode: str,
        usage: EmbeddingUsage,
    ) -> list[Chunk]:
        """Generate embeddings with chunking support."""

        start_time = time.time()

        try:
            if chunking_mode == "none":
                t0 = time.monotonic()
                embeddings = await self.client.generate_embeddings([text], usage)
                logger.debug(
                    f"Embedding API call: 1 text in {(time.monotonic() - t0) * 1000:.0f}ms"
                )
                chunks = [Chunk((0, len(text)), embeddings[0])]

            elif chunking_mode == "sentence":
                max_chars = (
                    resolve_chunk_size(chunk_size, self.max_model_len) * CHARS_PER_TOKEN
                )
                char_spans = Chunker.chunk_sentences_by_chars(text, max_chars)
                chunk_texts = [text[start:end] for start, end in char_spans]

                t0 = time.monotonic()
                embeddings = await self.client.generate_embeddings(chunk_texts, usage)
                logger.debug(
                    f"Embedding API call: {len(chunk_texts)} texts in {(time.monotonic() - t0) * 1000:.0f}ms"
                )
                chunks = [
                    Chunk(span, embedding)
                    for span, embedding in zip(char_spans, embeddings)
                ]

            elif chunking_mode == "fixed":
                max_chars = (
                    resolve_chunk_size(chunk_size, self.max_model_len) * CHARS_PER_TOKEN
                )
                char_spans = Chunker.chunk_by_chars(text, max_chars)
                chunk_texts = [text[start:end] for start, end in char_spans]

                t0 = time.monotonic()
                embeddings = await self.client.generate_embeddings(chunk_texts, usage)
                logger.debug(
                    f"Embedding API call: {len(chunk_texts)} texts in {(time.monotonic() - t0) * 1000:.0f}ms"
                )
                chunks = [
                    Chunk(span, embedding)
                    for span, embedding in zip(char_spans, embeddings)
                ]

            else:
                logger.warning(
                    f"Unsupported chunking mode: {chunking_mode}, using no chunking"
                )
                t0 = time.monotonic()
                embeddings = await self.client.generate_embeddings([text], usage)
                logger.debug(
                    f"Embedding API call: 1 text in {(time.monotonic() - t0) * 1000:.0f}ms"
                )
                chunks = [Chunk((0, len(text)), embeddings[0])]

            total_time = time.time() - start_time
            logger.info(
                f"OpenAI embedding generation complete - total_time: {total_time:.2f}s, "
                f"total_chunks: {len(chunks)}"
            )

            return chunks

        except Exception as e:
            logger.error(f"Error generating embeddings with OpenAI: {str(e)}")
            raise Exception(f"OpenAI embedding generation failed: {str(e)}")


class OpenAIEmbeddingClient:
    """Client for OpenAI-compatible Embedding API."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        dimensions: int | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url
        self.dimensions = dimensions
        self.embeddings_url = f"{base_url}/embeddings"

        self.client = outbound_client(
            timeout=httpx.Timeout(60.0, connect=10.0),
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )

    async def close(self):
        """Close the HTTP client."""
        await self.client.aclose()

    async def _make_request(self, texts: list[str]) -> dict:
        """Make a request to the embeddings API with retry logic."""
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        payload = {
            "model": self.model,
            "input": texts,
        }

        if self.dimensions:
            payload["dimensions"] = self.dimensions

        for attempt in range(OPENAI_MAX_RETRIES):
            try:
                response = await self.client.post(
                    self.embeddings_url, headers=headers, json=payload
                )

                if response.status_code == 200:
                    return response.json()
                elif response.status_code == 429:
                    retry_after = float(
                        response.headers.get(
                            "Retry-After", OPENAI_RETRY_DELAY * (2**attempt)
                        )
                    )
                    logger.warning(
                        f"Rate limited, retrying after {retry_after} seconds. Response: {response.text}"
                    )
                    await asyncio.sleep(min(retry_after, MAX_RETRY_DELAY))
                else:
                    error_msg = (
                        f"OpenAI API error: {response.status_code} - {response.text}"
                    )
                    if attempt < OPENAI_MAX_RETRIES - 1:
                        logger.warning(f"{error_msg}, retrying...")
                        await asyncio.sleep(OPENAI_RETRY_DELAY * (2**attempt))
                    else:
                        raise EmbeddingRequestError(error_msg, response.status_code)

            except httpx.RequestError as e:
                if attempt < OPENAI_MAX_RETRIES - 1:
                    logger.warning(f"Request error: {e}, retrying...")
                    await asyncio.sleep(OPENAI_RETRY_DELAY * (2**attempt))
                else:
                    raise Exception(
                        f"Failed to connect to OpenAI API {self.embeddings_url}: {e}"
                    )

        raise Exception(f"Failed after {OPENAI_MAX_RETRIES} retries")

    async def generate_embeddings(
        self, texts: list[str], usage: EmbeddingUsage
    ) -> list[list[float]]:
        """Generate embeddings for a list of texts."""
        if not texts:
            return []

        all_embeddings = []

        for batch_number, batch in enumerate(request_batches(texts), start=1):
            logger.debug(
                f"Generating embeddings for batch {batch_number} ({len(batch)} texts)"
            )

            response = await self._make_request(batch)
            usage.add_request(input_tokens_from_response(response))

            # Extract embeddings from response (sorted by index)
            sorted_data = sorted(response["data"], key=lambda x: x["index"])
            embeddings = [item["embedding"] for item in sorted_data]
            all_embeddings.extend(embeddings)

        return all_embeddings


embedding_providers.register(
    ProviderSpec(
        provider_type="local",
        label="Self-hosted",
        description="Self-hosted embeddings from any OpenAI-compatible server, such as HuggingFace TEI.",
        fields=(
            model_field("nomic-ai/nomic-embed-text-v1.5"),
            api_url_field("http://embeddings:8001/v1", required=True),
            MAX_MODEL_LEN_FIELD,
        ),
        featured=True,
        order=10,
        factory=lambda config: OpenAIEmbeddingProvider(
            api_key="not-needed",
            model=config.require_str("model"),
            base_url=config.require_str("apiUrl"),
            dimensions=None,
            max_model_len=config.require_int("maxModelLen"),
        ),
    )
)

embedding_providers.register(
    ProviderSpec(
        provider_type="openai",
        label="OpenAI",
        description="Embedding models via the OpenAI API.",
        fields=(
            model_field("text-embedding-3-small"),
            api_key_field(),
            api_url_field("https://api.openai.com/v1", label="Base URL"),
            DIMENSIONS_FIELD,
            MAX_MODEL_LEN_FIELD,
        ),
        featured=True,
        order=20,
        factory=lambda config: OpenAIEmbeddingProvider(
            api_key=config.require_str("apiKey"),
            model=config.require_str("model"),
            base_url=config.require_str("apiUrl"),
            dimensions=config.optional_int("dimensions"),
            max_model_len=config.require_int("maxModelLen"),
        ),
    )
)
