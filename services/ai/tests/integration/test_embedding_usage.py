"""Embedding calls are recorded in the token usage ledger."""

import asyncio
import io
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import httpx
import pytest
import respx

import db.connection
from db.usage_events import UsageEventsRepository
from db.usage_rollup import roll_up_batch
from embeddings import EmbeddingProvider, create_embedding_provider
from embeddings.batch_processor import EmbeddingBatchProcessor
from embeddings.bedrock import BedrockEmbeddingClient, BedrockEmbeddingProvider
from embeddings.cohere import CohereEmbeddingProvider
from schemas import EmbeddingRequest
from services.embedding_queue import EmbeddingQueueService
from state import AppState
from tests.helpers import (
    create_test_document_with_content,
    create_test_source,
    create_test_user,
    enqueue_document,
)

pytestmark = pytest.mark.integration

API_URL = "https://embeddings.example.test/v1"


@pytest.fixture(autouse=True)
async def ledger(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM token_usage_events")
        await conn.execute("DELETE FROM token_usage_rollups")


@pytest.fixture
def embeddings_api():
    """An OpenAI-compatible endpoint. Set ``usage`` to None to report no tokens."""
    api = SimpleNamespace(usage={"prompt_tokens": 12, "total_tokens": 12})

    def respond(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        body: dict = {
            "data": [{"index": i, "embedding": [0.1] * 1024} for i in range(len(texts))]
        }
        if api.usage is not None:
            body["usage"] = api.usage
        return httpx.Response(200, json=body)

    with respx.mock:
        respx.post(f"{API_URL}/embeddings").mock(side_effect=respond)
        yield api


def _openai_provider() -> EmbeddingProvider:
    return create_embedding_provider(
        "openai",
        {
            "apiKey": "sk-test",
            "model": "text-embedding-test",
            "apiUrl": API_URL,
            "maxModelLen": 8192,
        },
    )


async def _poll_ledger_rows(db_pool) -> list[asyncpg.Record]:
    """Usage writes are fire-and-forget; poll until a row lands."""
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM token_usage_events")
        if rows:
            return rows
        await asyncio.sleep(0.05)
    raise AssertionError("No ledger row")


async def _queue_one_document(db_pool) -> str:
    user_id, _ = await create_test_user(db_pool)
    source_id = await create_test_source(db_pool, user_id)
    doc_id = await create_test_document_with_content(
        db_pool, source_id, f"Content to embed for {user_id}."
    )
    await enqueue_document(db_pool, doc_id)
    return doc_id


def _batch_processor(
    db_pool, documents_repo, queue_repo, embeddings_repo
) -> EmbeddingBatchProcessor:
    async def get_text(content_id: str) -> str:
        async with db_pool.acquire() as conn:
            content = await conn.fetchval(
                "SELECT content FROM content_blobs WHERE id = $1", content_id
            )
        return content.decode()

    state = AppState()
    state.embedding_provider = _openai_provider()
    state.embedding_provider_type = "openai"
    state.content_storage = AsyncMock()
    state.content_storage.get_text = get_text
    return EmbeddingBatchProcessor(
        documents_repo, queue_repo, embeddings_repo, app_state=state
    )


async def test_indexing_batch_records_embedding_row(
    db_pool, documents_repo, queue_repo, embeddings_repo, embeddings_api
):
    doc_id = await _queue_one_document(db_pool)
    processor = _batch_processor(db_pool, documents_repo, queue_repo, embeddings_repo)

    await processor._process_online_batch()

    assert await embeddings_repo.get_for_document(doc_id)
    [row] = await _poll_ledger_rows(db_pool)
    assert row["kind"] == "embedding"
    assert row["purpose"] == "embedding_index"
    assert row["provider_type"] == "openai"
    assert row["model_name"] == "text-embedding-test"
    assert row["model_id"] is None
    assert row["user_id"] is None
    assert row["input_tokens"] == 12
    assert row["output_tokens"] == 0
    assert row["request_count"] == 1
    assert row["cost_cents"] is None


async def test_batch_loop_does_not_wait_for_ledger_write(
    db_pool, documents_repo, queue_repo, embeddings_repo, embeddings_api, monkeypatch
):
    release = asyncio.Event()
    written = asyncio.Event()
    insert = UsageEventsRepository.insert

    async def blocked_insert(self, event):
        await release.wait()
        await insert(self, event)
        written.set()

    monkeypatch.setattr(UsageEventsRepository, "insert", blocked_insert)
    doc_id = await _queue_one_document(db_pool)
    processor = _batch_processor(db_pool, documents_repo, queue_repo, embeddings_repo)

    await asyncio.wait_for(processor._process_online_batch(), timeout=10)

    assert await embeddings_repo.get_for_document(doc_id)
    assert not written.is_set()
    release.set()
    await asyncio.wait_for(written.wait(), timeout=5)


@pytest.mark.parametrize(
    ("usage", "input_tokens"),
    [({"total_tokens": 5}, 5), (None, 0)],
    ids=["tokens reported", "no tokens reported"],
)
async def test_query_embedding_records_embedding_row(
    db_pool, embeddings_api, usage, input_tokens
):
    embeddings_api.usage = usage
    state = AppState()
    state.embedding_provider = _openai_provider()
    queue = EmbeddingQueueService(state)
    await queue.start()
    try:
        request = EmbeddingRequest(
            texts=["a query"], task="query", chunking_mode="none"
        )
        await (await queue.enqueue(request, "test"))
    finally:
        await queue.stop()

    [row] = await _poll_ledger_rows(db_pool)
    assert row["kind"] == "embedding"
    assert row["purpose"] == "embedding_query"
    assert row["input_tokens"] == input_tokens
    assert row["request_count"] == 1


async def test_bedrock_records_one_row_for_all_its_requests(db_pool):
    """Bedrock makes one API request per chunk."""

    class FakeBedrockRuntime:
        def invoke_model(self, modelId: str, body: str):
            response = {"embedding": [0.1], "inputTextTokenCount": 4}
            return {"body": io.BytesIO(json.dumps(response).encode())}

    provider = BedrockEmbeddingProvider.__new__(BedrockEmbeddingProvider)
    provider.model_id = "titan-test"
    provider.max_model_len = 8192
    provider.client = BedrockEmbeddingClient.__new__(BedrockEmbeddingClient)
    provider.client.model_id = "titan-test"
    provider.client.client = FakeBedrockRuntime()

    chunks = await provider.generate_embeddings("abcdef" * 3, "passage", 2, "fixed")

    [row] = await _poll_ledger_rows(db_pool)
    assert len(chunks) > 1
    assert row["provider_type"] == "bedrock"
    assert row["request_count"] == len(chunks)
    assert row["input_tokens"] == 4 * len(chunks)


@pytest.mark.parametrize(
    ("meta", "input_tokens"),
    [(SimpleNamespace(billed_units=SimpleNamespace(input_tokens=7.0)), 7), (None, 0)],
    ids=["tokens reported", "no tokens reported"],
)
async def test_cohere_records_billed_tokens(db_pool, meta, input_tokens):
    provider = CohereEmbeddingProvider.__new__(CohereEmbeddingProvider)
    provider.model = "cohere-test"
    provider.dimensions = None
    provider.client = AsyncMock()
    provider.client.embed.return_value = SimpleNamespace(
        embeddings=SimpleNamespace(float_=[[0.1]]), meta=meta
    )

    await provider.generate_embeddings("hello", "query", None, "none")

    [row] = await _poll_ledger_rows(db_pool)
    assert row["provider_type"] == "cohere"
    assert row["input_tokens"] == input_tokens
    assert row["request_count"] == 1


async def test_rolled_up_embedding_row_is_in_daily_totals(db_pool, embeddings_api):
    await _openai_provider().generate_embeddings("hello", "query", None, "none")
    await _poll_ledger_rows(db_pool)

    async with db_pool.acquire() as conn:
        assert await roll_up_batch(conn, 100, "UTC") == 1
        [total] = await conn.fetch(
            "SELECT * FROM token_usage_rollups WHERE grain = 'day'"
        )

    assert total["kind"] == "embedding"
    assert total["purpose"] == "embedding_query"
    assert total["input_tokens"] == 12
    assert total["request_count"] == 1
