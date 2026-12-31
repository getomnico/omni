import logging
import time

import cohere

from . import EmbeddingProvider, Chunk
from .options import resolve_chunk_size
from .usage import EmbeddingUsage, record_embedding_usage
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


class CohereEmbeddingProvider(EmbeddingProvider):
    """Provider for Cohere Embeddings API."""

    provider_type = "cohere"

    MAX_BATCH_SIZE = 96
    CHARS_PER_TOKEN = 3
    TASK_MAP = {"query": "search_query", "passage": "search_document"}

    def __init__(
        self,
        api_key: str,
        model: str,
        api_url: str | None,
        max_model_len: int,
        dimensions: int | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.max_model_len = max_model_len
        self.dimensions = dimensions

        if not self.api_key:
            raise ValueError("api_key is required for Cohere provider")

        self.client = cohere.AsyncClientV2(
            api_key=self.api_key,
            base_url=api_url or None,
            httpx_client=outbound_client(timeout=300, follow_redirects=True),
        )

        logger.info(
            f"Initialized Cohere embedding provider - model: {model}, max_model_len: {max_model_len}"
        )

    def _map_task(self, task: str) -> str:
        return self.TASK_MAP.get(task, task)

    def get_model_name(self) -> str:
        return self.model

    async def _embed_texts(
        self, texts: list[str], input_type: str, usage: EmbeddingUsage
    ) -> list[list[float]]:
        if not texts:
            return []

        all_embeddings: list[list[float]] = []

        for i in range(0, len(texts), self.MAX_BATCH_SIZE):
            batch = texts[i : i + self.MAX_BATCH_SIZE]
            logger.info(
                f"Generating embeddings for batch {i // self.MAX_BATCH_SIZE + 1} ({len(batch)} texts)"
            )

            kwargs: dict = {
                "model": self.model,
                "input_type": input_type,
                "embedding_types": ["float"],
                "texts": batch,
                "truncate": "NONE",
            }
            if self.dimensions:
                kwargs["output_dimension"] = self.dimensions

            response = await self.client.embed(**kwargs)
            billed = response.meta.billed_units if response.meta else None
            usage.add_request(
                int(billed.input_tokens)
                if billed and billed.input_tokens is not None
                else None
            )
            all_embeddings.extend(response.embeddings.float_)

        return all_embeddings

    async def generate_embeddings(
        self,
        text: str,
        task: str,
        chunk_size: int | None,
        chunking_mode: str,
    ) -> list[Chunk]:
        with record_embedding_usage(self.provider_type, self.model, task) as usage:
            return await self._generate_embeddings(
                text, task, chunk_size, chunking_mode, usage
            )

    async def _generate_embeddings(
        self,
        text: str,
        task: str,
        chunk_size: int | None,
        chunking_mode: str,
        usage: EmbeddingUsage,
    ) -> list[Chunk]:
        start_time = time.time()

        cohere_task = self._map_task(task)

        try:
            if chunking_mode == "none":
                embeddings = await self._embed_texts([text], cohere_task, usage)
                chunks = [Chunk((0, len(text)), embeddings[0])]

            elif chunking_mode == "sentence":
                max_chars = (
                    resolve_chunk_size(chunk_size, self.max_model_len)
                    * self.CHARS_PER_TOKEN
                )
                char_spans = Chunker.chunk_sentences_by_chars(text, max_chars)
                chunk_texts = [text[start:end] for start, end in char_spans]

                embeddings = await self._embed_texts(chunk_texts, cohere_task, usage)
                chunks = [
                    Chunk(span, embedding)
                    for span, embedding in zip(char_spans, embeddings)
                ]

            elif chunking_mode == "fixed":
                max_chars = (
                    resolve_chunk_size(chunk_size, self.max_model_len)
                    * self.CHARS_PER_TOKEN
                )
                char_spans = Chunker.chunk_by_chars(text, max_chars)
                chunk_texts = [text[start:end] for start, end in char_spans]

                embeddings = await self._embed_texts(chunk_texts, cohere_task, usage)
                chunks = [
                    Chunk(span, embedding)
                    for span, embedding in zip(char_spans, embeddings)
                ]

            else:
                logger.warning(
                    f"Unsupported chunking mode: {chunking_mode}, using no chunking"
                )
                embeddings = await self._embed_texts([text], cohere_task, usage)
                chunks = [Chunk((0, len(text)), embeddings[0])]

            end_time = time.time()
            total_time = end_time - start_time
            logger.info(
                f"Cohere embedding generation complete - total_time: {total_time:.2f}s, "
                f"total_chunks: {len(chunks)}"
            )

            return chunks

        except Exception as e:
            logger.error(f"Error generating embeddings with Cohere: {str(e)}")
            raise Exception(f"Cohere embedding generation failed: {str(e)}")


embedding_providers.register(
    ProviderSpec(
        provider_type="cohere",
        label="Cohere",
        description="Embed models via the Cohere API.",
        fields=(
            model_field("embed-v4.0"),
            api_key_field(),
            api_url_field("https://api.cohere.com/v2/embed"),
            DIMENSIONS_FIELD,
            MAX_MODEL_LEN_FIELD,
        ),
        order=40,
        factory=lambda config: CohereEmbeddingProvider(
            api_key=config.require_str("apiKey"),
            model=config.require_str("model"),
            api_url=config.optional_str("apiUrl"),
            max_model_len=config.require_int("maxModelLen"),
            dimensions=config.optional_int("dimensions"),
        ),
    )
)
