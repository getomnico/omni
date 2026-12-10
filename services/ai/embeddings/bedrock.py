import asyncio
import logging
import time
import boto3
import json

from . import EmbeddingProvider, Chunk
from .options import resolve_chunk_size
from .usage import EmbeddingUsage, record_embedding_usage
from processing import Chunker
from config import AWS_REGION
from provider_registry import ProviderSpec
from .registry import MAX_MODEL_LEN_FIELD, embedding_providers, model_field


logger = logging.getLogger(__name__)


class BedrockEmbeddingProvider(EmbeddingProvider):
    """Provider for AWS Bedrock Embeddings API (Amazon Titan)."""

    CHARS_PER_TOKEN = 3
    provider_type = "bedrock"

    def __init__(self, model_id: str, region_name: str, max_model_len: int):
        self.model_id = model_id
        self.region_name = region_name
        self.max_model_len = max_model_len

        if not model_id:
            raise ValueError("model_id is required when using Bedrock model provider.")

        self.client = BedrockEmbeddingClient(self.model_id, self.region_name)

        logger.info(
            f"Initialized Bedrock embedding provider - model: {model_id}, max_model_len: {max_model_len}"
        )

    async def generate_embeddings(
        self,
        text: str,
        task: str,
        chunk_size: int | None,
        chunking_mode: str,
    ) -> list[Chunk]:
        """
        Generate embeddings using AWS Bedrock with chunking support.
        Runs in executor to avoid blocking the event loop with synchronous boto3 calls.
        """
        loop = asyncio.get_event_loop()
        with record_embedding_usage(self.provider_type, self.model_id, task) as usage:
            return await loop.run_in_executor(
                None,  # Use default executor
                self._generate_embeddings_with_bedrock,
                text,
                chunk_size,
                chunking_mode,
                usage,
            )

    def get_model_name(self) -> str:
        """Get the name of the Bedrock model being used."""
        return self.model_id

    def _generate_embeddings_with_bedrock(
        self,
        text: str,
        chunk_size: int | None,
        chunking_mode: str,
        usage: EmbeddingUsage,
    ) -> list[Chunk]:
        """Generate embeddings using AWS Bedrock with chunking support."""

        start_time = time.time()

        try:
            if chunking_mode == "none":
                embeddings = self.client.generate_embeddings([text], usage)
                chunks = [Chunk((0, len(text)), embeddings[0])]

            elif chunking_mode == "sentence":
                max_chars = (
                    resolve_chunk_size(chunk_size, self.max_model_len)
                    * self.CHARS_PER_TOKEN
                )
                char_spans = Chunker.chunk_sentences_by_chars(text, max_chars)

                chunk_texts = [text[start:end] for start, end in char_spans]

                if chunk_texts:
                    embeddings = self.client.generate_embeddings(chunk_texts, usage)
                    chunks = [
                        Chunk(span, embedding)
                        for span, embedding in zip(char_spans, embeddings)
                    ]
                else:
                    embeddings = self.client.generate_embeddings([text], usage)
                    chunks = [Chunk((0, len(text)), embeddings[0])]

            elif chunking_mode == "fixed":
                max_chars = (
                    resolve_chunk_size(chunk_size, self.max_model_len)
                    * self.CHARS_PER_TOKEN
                )
                char_spans = Chunker.chunk_by_chars(text, max_chars)

                chunk_texts = [text[start:end] for start, end in char_spans]

                embeddings = self.client.generate_embeddings(chunk_texts, usage)
                chunks = [
                    Chunk(span, embedding)
                    for span, embedding in zip(char_spans, embeddings)
                ]

            else:
                logger.warning(
                    f"Unsupported chunking mode: {chunking_mode}, using no chunking"
                )
                embeddings = self.client.generate_embeddings([text], usage)
                chunks = [Chunk((0, len(text)), embeddings[0])]

            end_time = time.time()
            total_time = end_time - start_time
            logger.info(
                f"Bedrock embedding generation complete - total_time: {total_time:.2f}s, "
                f"total_chunks: {len(chunks)}"
            )

            return chunks

        except Exception as e:
            logger.error(f"Error generating embeddings with Bedrock: {str(e)}")
            raise Exception(f"Bedrock embedding generation failed: {str(e)}")


class BedrockEmbeddingClient:
    """Client for AWS Bedrock Embedding API."""

    MAX_RETRIES = 3
    RETRY_DELAY = 1.0

    def __init__(self, model_id: str, region_name: str):
        self.model_id = model_id
        self.region_name = region_name

        if not self.model_id:
            raise ValueError("model_id is required for Bedrock embeddings")

        if region_name:
            self.client = boto3.client("bedrock-runtime", region_name=region_name)
            logger.info(f"Created Bedrock client for region: {region_name}")
        else:
            self.client = boto3.client("bedrock-runtime")
            logger.info("Created Bedrock client with auto-detected region")

    def generate_embeddings(
        self, texts: list[str], usage: EmbeddingUsage
    ) -> list[list[float]]:
        """Generate embeddings for a list of texts."""
        if not texts:
            return []

        all_embeddings = []

        for text in texts:
            native_request = {"inputText": text}
            request_body = json.dumps(native_request)

            for attempt in range(self.MAX_RETRIES):
                try:
                    response = self.client.invoke_model(
                        modelId=self.model_id, body=request_body
                    )

                    model_response = json.loads(response["body"].read())
                    embedding = model_response["embedding"]
                    all_embeddings.append(embedding)
                    usage.add_request(model_response.get("inputTextTokenCount"))

                    if "inputTextTokenCount" in model_response:
                        logger.debug(
                            f"Input tokens: {model_response['inputTextTokenCount']}, Embedding size: {len(embedding)}"
                        )

                    break

                except Exception as e:
                    if attempt < self.MAX_RETRIES - 1:
                        logger.warning(f"Bedrock API error: {e}, retrying...")
                        time.sleep(self.RETRY_DELAY * (2**attempt))
                    else:
                        logger.error(
                            f"Failed to get embeddings from Bedrock after {self.MAX_RETRIES} retries: {e}"
                        )
                        raise Exception(f"Bedrock embedding failed: {e}")

        return all_embeddings


embedding_providers.register(
    ProviderSpec(
        provider_type="bedrock",
        label="AWS Bedrock",
        description="Embedding models via AWS Bedrock with IAM auth.",
        fields=(
            model_field("amazon.titan-embed-text-v2:0", label="Model ID"),
            MAX_MODEL_LEN_FIELD,
        ),
        setup_notice="Ensure the AI service has IAM permissions to invoke Bedrock embedding models.",
        order=50,
        factory=lambda config: BedrockEmbeddingProvider(
            model_id=config.require_str("model"),
            region_name=AWS_REGION or None,
            max_model_len=config.require_int("maxModelLen"),
        ),
    )
)
