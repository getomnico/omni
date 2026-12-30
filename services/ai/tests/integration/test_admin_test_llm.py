"""API contract tests for POST /admin/providers/{provider_id}/test."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from google.auth.exceptions import DefaultCredentialsError
from google.genai.errors import ClientError
from google.genai.models import AsyncModels
from httpx import ASGITransport, AsyncClient

from db.model_providers import ModelProviderRecord
from providers import ProviderError, ProviderType
from routers import model_providers
from routers.model_providers import AvailableModel
from routers.model_providers import router as model_providers_router


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(model_providers_router)
    return app


@pytest.fixture
async def admin_client():
    async with AsyncClient(
        transport=ASGITransport(app=_build_app()), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
def save_provider(monkeypatch):
    """Makes the endpoints find one saved provider, with the id "p1"."""

    def save(provider_type: str, **config: str) -> None:
        async def get(_self, provider_id: str) -> ModelProviderRecord | None:
            if provider_id != "p1":
                return None
            now = datetime.now(UTC)
            return ModelProviderRecord(
                id="p1",
                name="Saved",
                provider_type=provider_type,
                config=dict(config),
                is_deleted=True,
                created_at=now,
                updated_at=now,
            )

        monkeypatch.setattr(model_providers.ModelProvidersRepository, "get", get)

    return save


@pytest.mark.integration
async def test_unknown_provider_is_not_tested(admin_client, save_provider):
    save_provider("openai_compatible", apiUrl="https://api.example.com")
    for path in ("test", "models", "models/catalog"):
        resp = await admin_client.post(
            f"/admin/providers/p2/{path}", json={"base_url": "http://169.254.169.254"}
        )
        assert resp.status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize("path", ["test", "models", "models/catalog"])
async def test_provider_types_with_an_address_are_gone(admin_client, path):
    resp = await admin_client.post(
        f"/admin/provider/openai_compatible/{path}",
        json={"base_url": "http://169.254.169.254"},
    )
    assert resp.status_code == 404


@pytest.mark.integration
async def test_own_address_is_refused(admin_client, save_provider):
    save_provider("openai_compatible", apiUrl="http://127.0.0.1:9")
    body = (await admin_client.post("/admin/providers/p1/test")).json()
    assert body["ok"] is False
    assert "the Omni container itself" in body["error"]


@pytest.mark.integration
async def test_test_provider_surfaces_provider_error(admin_client, save_provider):
    save_provider("bedrock", regionName="us-east-1")
    fake_provider = AsyncMock()
    fake_provider.model_name = "anthropic.claude-sonnet-4-20250514-v1:0"
    fake_provider.provider_type = ProviderType.BEDROCK
    list_models = AsyncMock(
        side_effect=ProviderError(
            "404: Model use case details have not been submitted for this account.",
            provider_type=ProviderType.BEDROCK,
            model="anthropic.claude-sonnet-4-20250514-v1:0",
            status_code=404,
        )
    )

    with (
        patch(
            "routers.model_providers.create_llm_provider", return_value=fake_provider
        ),
        patch("routers.model_providers._list_provider_models", list_models),
    ):
        resp = await admin_client.post("/admin/providers/p1/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Model use case details" in body["error"]
    assert "Model use case details" in body["detail"]
    assert body["provider"] == "bedrock"
    assert body["status_code"] == 404
    assert body["model"] is None


@pytest.mark.integration
async def test_unknown_host_is_named_and_the_key_is_not_sent_back(
    admin_client, save_provider
):
    save_provider(
        "openai_compatible", apiUrl="https://nowhere.invalid/v1", apiKey="sk-secret"
    )
    resp = await admin_client.post("/admin/providers/p1/test")

    body = resp.json()
    assert body["error"] == (
        "Host not found: nowhere.invalid. Check the address for typos"
    )
    assert "GET https://nowhere.invalid/v1/models" in body["detail"]
    assert "sk-secret" not in resp.text


@pytest.mark.integration
async def test_test_provider_uses_the_saved_config(admin_client, save_provider):
    save_provider("openai_compatible", apiUrl="http://llama-cpp:8000", apiKey="x")
    fake_provider = AsyncMock()
    fake_provider.model_name = "llama-3"
    fake_provider.provider_type = ProviderType.OPENAI_COMPATIBLE
    list_models = AsyncMock(
        return_value=[AvailableModel(model_id="llama-3", display_name="llama-3")]
    )

    with (
        patch(
            "routers.model_providers.create_llm_provider", return_value=fake_provider
        ) as create_provider,
        patch("routers.model_providers._list_provider_models", list_models),
    ):
        resp = await admin_client.post("/admin/providers/p1/test")

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["model"] == "llama-3"
    list_models.assert_awaited_once()
    create_provider.assert_called_once_with(
        "openai_compatible",
        base_url="http://llama-cpp:8000",
        endpoint_url="http://llama-cpp:8000",
        api_key="x",
    )


@pytest.mark.integration
async def test_openai_compatible_without_model_tests_models_endpoint(
    admin_client, save_provider
):
    save_provider("openai_compatible", apiUrl="https://api.deepseek.com", apiKey="x")
    list_models = AsyncMock(
        return_value=[
            AvailableModel(model_id="deepseek-v4-flash", display_name="DeepSeek")
        ]
    )

    with patch("routers.model_providers._list_provider_models", list_models):
        resp = await admin_client.post("/admin/providers/p1/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["model"] == "deepseek-v4-flash"
    list_models.assert_awaited_once()


@pytest.mark.integration
async def test_bedrock_without_model_tests_provider_level_connection(
    admin_client, save_provider
):
    save_provider("bedrock", regionName="us-east-1")
    fake_provider = AsyncMock()
    fake_provider.model_name = "default-bedrock-model"
    fake_provider.provider_type = ProviderType.BEDROCK
    list_models = AsyncMock(
        return_value=[
            AvailableModel(
                model_id="anthropic.claude-sonnet-4-5", display_name="Claude Sonnet"
            )
        ]
    )

    with (
        patch(
            "routers.model_providers.create_llm_provider", return_value=fake_provider
        ),
        patch("routers.model_providers._list_provider_models", list_models),
    ):
        resp = await admin_client.post("/admin/providers/p1/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["model"] == "anthropic.claude-sonnet-4-5"
    list_models.assert_awaited_once()


@pytest.mark.integration
async def test_azure_foundry_without_model_tests_provider_level_connection(
    admin_client, save_provider
):
    save_provider("azure_foundry", apiUrl="https://example.services.ai.azure.com")
    fake_provider = AsyncMock()
    fake_provider.model_name = "gpt-4o"
    fake_provider.provider_type = ProviderType.AZURE_FOUNDRY
    list_models = AsyncMock(
        return_value=[AvailableModel(model_id="gpt-4o", display_name="GPT-4o")]
    )

    with (
        patch(
            "routers.model_providers.create_llm_provider", return_value=fake_provider
        ),
        patch("routers.model_providers._list_provider_models", list_models),
    ):
        resp = await admin_client.post("/admin/providers/p1/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["model"] == "gpt-4o"
    list_models.assert_awaited_once()


@pytest.mark.integration
async def test_vertex_ai_without_model_tests_provider_level_connection(
    admin_client, save_provider
):
    save_provider("vertex_ai", regionName="us-central1", projectId="project")
    fake_provider = AsyncMock()
    fake_provider.model_name = "gemini-2.5-flash"
    fake_provider.provider_type = ProviderType.VERTEX_AI
    list_models = AsyncMock(
        return_value=[
            AvailableModel(
                model_id="publishers/google/models/gemini-2.5-flash",
                display_name="Gemini 2.5 Flash",
            )
        ]
    )

    with (
        patch(
            "routers.model_providers.create_llm_provider", return_value=fake_provider
        ),
        patch("routers.model_providers._list_provider_models", list_models),
    ):
        resp = await admin_client.post("/admin/providers/p1/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["model"] == "publishers/google/models/gemini-2.5-flash"
    list_models.assert_awaited_once()


@pytest.mark.integration
async def test_list_provider_models_returns_normalized_models(
    admin_client, save_provider
):
    save_provider("openai_compatible", apiUrl="https://api.deepseek.com", apiKey="x")
    fake_provider = AsyncMock()
    fake_provider.provider_type = ProviderType.OPENAI_COMPATIBLE
    discovered_models = AsyncMock(
        return_value=[
            AvailableModel(
                model_id="deepseek-v4-flash", display_name="DeepSeek v4 Flash"
            ),
            AvailableModel(model_id="deepseek-v4-pro", display_name="DeepSeek v4 Pro"),
        ]
    )

    with (
        patch(
            "routers.model_providers.create_llm_provider", return_value=fake_provider
        ),
        patch("routers.model_providers._list_provider_models", discovered_models),
    ):
        resp = await admin_client.post("/admin/providers/p1/models")

    assert resp.status_code == 200
    assert resp.json() == {
        "models": [
            # The stronger model comes first.
            {"model_id": "deepseek-v4-pro", "display_name": "DeepSeek v4 Pro"},
            {"model_id": "deepseek-v4-flash", "display_name": "DeepSeek v4 Flash"},
        ]
    }
    discovered_models.assert_awaited_once()


def _google_key_error() -> ClientError:
    return ClientError(
        400,
        {
            "error": {
                "code": 400,
                "message": "API key not valid. Please pass a valid API key.",
                "status": "INVALID_ARGUMENT",
                "details": [{"reason": "API_KEY_INVALID"}],
            }
        },
    )


@pytest.mark.integration
async def test_gemini_wrong_key_fails_the_test(admin_client, save_provider):
    save_provider("gemini", apiKey="wrong-key")

    with patch.object(AsyncModels, "list", AsyncMock(side_effect=_google_key_error())):
        body = (await admin_client.post("/admin/providers/p1/test")).json()

    assert body["ok"] is False
    assert body["error"].startswith("The server rejected the API key (HTTP 400)")
    assert "API key not valid" in body["detail"]
    assert body["status_code"] == 400


@pytest.mark.integration
async def test_vertex_ai_without_credentials_fails_the_test(
    admin_client, save_provider
):
    save_provider("vertex_ai", regionName="us-central1", projectId="project")

    with patch(
        "google.auth.default",
        side_effect=DefaultCredentialsError("no credentials here"),
    ):
        body = (await admin_client.post("/admin/providers/p1/test")).json()

    assert body["ok"] is False
    assert body["error"].startswith("No Google Cloud credentials were found")


@pytest.mark.integration
async def test_vertex_ai_test_asks_for_the_projects_models(admin_client, save_provider):
    save_provider("vertex_ai", regionName="us-central1", projectId="project")
    list_models = AsyncMock()

    with (
        patch("google.auth.default", return_value=(MagicMock(), "project")),
        patch.object(AsyncModels, "list", list_models),
    ):
        body = (await admin_client.post("/admin/providers/p1/test")).json()

    assert body["ok"] is True
    list_models.assert_awaited_once_with(config={"page_size": 1, "query_base": False})
