"""Unit tests for the /health endpoint."""

from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from config import PORT
from embeddings import EmbeddingProvider
from routers.health import router as health_router
from state import AppState


def _client(state: AppState) -> TestClient:
    app = FastAPI()
    app.state = state  # type: ignore[assignment]
    app.include_router(health_router)
    return TestClient(app)


def test_health_is_ok_without_embedding_provider():
    response = _client(AppState()).get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "service": "ai",
        "port": PORT,
        "embedding_provider": None,
        "embedding_model": None,
    }


def test_health_reports_configured_embedding_provider():
    provider = MagicMock(spec=EmbeddingProvider)
    provider.get_model_name.return_value = "jina-embeddings-v3"
    state = AppState(embedding_provider=provider, embedding_provider_type="jina")

    response = _client(state).get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["embedding_provider"] == "jina"
    assert body["embedding_model"] == "jina-embeddings-v3"
