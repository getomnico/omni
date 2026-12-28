"""
Embedding Provider abstraction layer for supporting multiple embedding providers.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass
class Chunk:
    """Represents a text chunk with its embedding and position in the original text."""

    span: tuple[int, int]  # (start_char, end_char) in original text
    embedding: list[float]


class EmbeddingRequestError(Exception):
    """The embedding API answered with an error."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class EmbeddingProvider(ABC):
    """Abstract base class for embedding providers."""

    # The configured type, as recorded in the usage ledger. One class can serve
    # several types, so create_embedding_provider overrides the class default.
    provider_type: str

    @abstractmethod
    async def generate_embeddings(
        self,
        text: str,
        task: str,
        chunk_size: int | None,
        chunking_mode: str,
    ) -> list[Chunk]:
        """
        Generate embeddings for a single input text with configurable chunking.

        Args:
            text: Input text to embed
            task: Task type ('query' or 'passage')
            chunk_size: Number of tokens per chunk
            chunking_mode: One of 'none', 'fixed', 'sentence'

        Returns:
            List of chunks. Each chunk contains:
            - span: (start_char, end_char) position in original text
            - embedding: The embedding vector as a list of floats
        """
        pass

    @abstractmethod
    def get_model_name(self) -> str:
        """Get the name/identifier of the embedding model being used."""
        pass


from provider_registry import ConfigValue, import_provider_modules

from .registry import embedding_providers

import_provider_modules(
    __package__, __path__, skip={"batch_processor", "options", "registry", "usage"}
)

from .jina import JinaEmbeddingProvider
from .bedrock import BedrockEmbeddingProvider
from .openai import OpenAIEmbeddingProvider
from .cohere import CohereEmbeddingProvider


def create_embedding_provider(
    provider_type: str, config: Mapping[str, ConfigValue]
) -> EmbeddingProvider:
    """Build an embedding provider from its stored config (camelCase keys, as saved by the web app)."""
    provider = embedding_providers.create(provider_type, config)
    provider.provider_type = provider_type
    return provider


__all__ = [
    "EmbeddingProvider",
    "Chunk",
    "EmbeddingRequestError",
    "JinaEmbeddingProvider",
    "BedrockEmbeddingProvider",
    "OpenAIEmbeddingProvider",
    "CohereEmbeddingProvider",
    "create_embedding_provider",
    "embedding_providers",
]
