"""Request batching of the OpenAI embedding client.

OpenAI rejects an embeddings request with more than 2048 inputs or more than
300,000 tokens summed over its inputs. Batching only by count let one large
document produce a 704,079-token request.
"""

import json

import httpx
import pytest
import respx

from embeddings.openai import (
    OPENAI_MAX_BATCH_SIZE,
    OPENAI_MAX_TOKENS_PER_REQUEST,
    OpenAIEmbeddingClient,
    estimated_tokens,
    request_batches,
)
from embeddings.usage import EmbeddingUsage

pytestmark = pytest.mark.unit

EMBEDDINGS_URL = "https://api.openai.test/v1/embeddings"


def test_estimate_counts_utf8_bytes():
    assert estimated_tokens("abc") == 3
    assert estimated_tokens("Grüße") == 7
    assert estimated_tokens("今日") == 6


def test_batches_stay_within_token_cap():
    texts = [f"{i:04d}" + "x" * 1532 for i in range(1_900)]

    batches = request_batches(texts)

    assert [text for batch in batches for text in batch] == texts
    assert len(batches) > 1
    for batch in batches:
        assert len(batch) <= OPENAI_MAX_BATCH_SIZE
        assert sum(estimated_tokens(t) for t in batch) <= OPENAI_MAX_TOKENS_PER_REQUEST


def test_batches_stay_within_input_count_cap():
    texts = ["short text"] * 5_000

    batches = request_batches(texts)

    assert [len(batch) for batch in batches] == [2048, 2048, 904]


def test_text_over_token_cap_gets_a_request_of_its_own():
    oversized = "y" * (OPENAI_MAX_TOKENS_PER_REQUEST + 1)

    batches = request_batches(["before", oversized, "after"])

    assert batches == [["before"], [oversized], ["after"]]


def test_multibyte_text_is_counted_by_bytes():
    umlauts = "ü" * 100_000  # 200,000 bytes each

    batches = request_batches([umlauts, umlauts])

    assert batches == [[umlauts], [umlauts]]


@pytest.mark.asyncio
async def test_client_splits_requests_and_keeps_order():
    sent_inputs: list[list[str]] = []

    def embeddings_api(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        tokens = sum(len(text.encode("utf-8")) for text in inputs)
        if tokens > OPENAI_MAX_TOKENS_PER_REQUEST:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": f"Requested {tokens} tokens, max 300000 tokens per request"
                    }
                },
            )
        sent_inputs.append(inputs)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": index, "embedding": [float(text[:4]), 0.0]}
                    for index, text in enumerate(inputs)
                ],
                "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
            },
        )

    texts = [f"{i:04d}" + "x" * 1532 for i in range(500)]
    client = OpenAIEmbeddingClient(
        api_key="sk-test",
        model="text-embedding-3-small",
        base_url="https://api.openai.test/v1",
    )
    try:
        with respx.mock:
            respx.post(EMBEDDINGS_URL).mock(side_effect=embeddings_api)
            embeddings = await client.generate_embeddings(texts, EmbeddingUsage())
    finally:
        await client.close()

    assert len(sent_inputs) == 3
    assert [inputs for batch in sent_inputs for inputs in batch] == texts
    assert [embedding[0] for embedding in embeddings] == [float(i) for i in range(500)]
