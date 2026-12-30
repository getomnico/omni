import asyncio
import datetime
import logging
import time

from fastapi import APIRouter, HTTPException, Request
from google import genai
from pydantic import BaseModel

from config import AWS_REGION, USAGE_TIMEZONE
from db import ModelsRepository
from db.model_providers import ModelProviderRecord, ModelProvidersRepository
from db.token_allowance import TokenAllowanceRepository
from outbound import (
    connection_failure_detail,
    connection_failure_message,
    error_status_code,
    public_url,
    redact,
)
from providers import LLMProvider, ProviderError, ProviderType, create_llm_provider
from providers.anthropic import AnthropicProvider
from providers.azure_foundry import AzureFoundryProvider
from providers.bedrock import BedrockProvider
from providers.gemini import GeminiProvider
from providers.openai import OpenAIProvider
from providers.openai_compatible import OpenAICompatibleProvider
from providers.vertex_ai import VertexAIProvider
from routing import ModelTier, load_tier_list
from services.providers import load_models
from services.token_allowance import next_month_start, token_allowance_gate

router = APIRouter(tags=["model-providers"])
logger = logging.getLogger(__name__)


class ActiveModel(BaseModel):
    id: str
    modelId: str
    displayName: str
    providerType: str
    isDefault: bool
    supportsVision: bool
    routingTier: ModelTier | None
    tierListVersion: int


@router.get("/models", response_model=list[ActiveModel])
async def list_models(request: Request) -> list[ActiveModel]:
    """Return active models (no secrets), with vision capability and routing tier."""
    repo = ModelsRepository()
    records = await repo.list_active()
    cache = request.app.state.provider_cache
    tier_list = load_tier_list()
    result = []
    for r in records:
        resolved = await cache.resolve_for_model(r.id)
        result.append(
            ActiveModel(
                id=r.id,
                modelId=r.model_id,
                displayName=r.display_name,
                providerType=r.provider_type,
                isDefault=r.is_default,
                supportsVision=bool(resolved.supports_vision) if resolved else False,
                routingTier=tier_list.tier_for(r.model_id, r.display_name, r.tier),
                tierListVersion=tier_list.version,
            )
        )
    return result


class ModelRatingRequest(BaseModel):
    modelId: str
    displayName: str


class ModelRating(BaseModel):
    routingTier: ModelTier | None


@router.post("/admin/models/rating", response_model=ModelRating)
async def rate_model(req: ModelRatingRequest) -> ModelRating:
    """The tier list's rating for a model that hasn't been added yet."""
    entry = load_tier_list().match(req.modelId, req.displayName)
    return ModelRating(routingTier=entry.tier if entry else None)


@router.post("/admin/reload-providers")
async def reload_providers(request: Request):
    """Reload model instances from the database.

    With DB-backed resolution the cache is populated on demand, so this
    just clears the cache to force a fresh fetch next time.
    """
    request.app.state.provider_cache.clear()
    token_allowance_gate.clear()
    logger.info("Provider cache cleared via admin reload")
    return {"status": "ok"}


class TestModelResponse(BaseModel):
    ok: bool
    error: str | None = None
    detail: str | None = None
    provider: ProviderType | None = None
    status_code: int | None = None
    model: str | None = None
    latency_ms: int | None = None


class AvailableModel(BaseModel):
    model_id: str
    display_name: str


class ListProviderModelsResponse(BaseModel):
    models: list[AvailableModel]


DISCOVERED_MODELS_LIMIT = 3
# Full-catalog listing for the admin model picker; bounded so a huge
# upstream catalog can't stall serialization.
DISCOVERY_CATALOG_LIMIT = 500


async def _saved_provider(provider_id: str) -> ModelProviderRecord:
    """The provider to test. Callers name a saved one, and never send an address.

    This includes deleted rows: the web app saves a config as one to test it
    before the provider is added or changed.
    """
    record = await ModelProvidersRepository().get(provider_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    return record


def _build_provider(record: ModelProviderRecord) -> LLMProvider:
    config = record.config
    kwargs = {
        "api_key": config.get("apiKey"),
        "base_url": config.get("apiUrl"),
        "endpoint_url": config.get("apiUrl"),
        "region_name": config.get("regionName"),
        "region": config.get("regionName"),
        "project_id": config.get("projectId"),
    }
    if record.provider_type == ProviderType.BEDROCK:
        kwargs["region_name"] = kwargs["region_name"] or AWS_REGION
    return create_llm_provider(
        record.provider_type, **{k: v for k, v in kwargs.items() if v}
    )


# These send requests to an address that an admin entered.
_CUSTOM_ADDRESS_TYPES = (ProviderType.OPENAI_COMPATIBLE, ProviderType.AZURE_FOUNDRY)


def _failure(record: ModelProviderRecord, e: Exception) -> TestModelResponse:
    provider_type = ProviderType(record.provider_type)
    secret = record.config.get("apiKey")
    # ProviderError messages are written for the admin, and are about a known service.
    custom = provider_type in _CUSTOM_ADDRESS_TYPES
    if isinstance(e, ProviderError) and not custom:
        message = e.message
    else:
        message = connection_failure_message(e, record.config.get("apiUrl"))
    return TestModelResponse(
        ok=False,
        error=redact(message, secret),
        detail=connection_failure_detail(e, secret=secret, include_reply=not custom),
        provider=provider_type,
        status_code=error_status_code(e),
    )


def _display_name(model_id: str, candidate: object = None) -> str:
    return candidate if isinstance(candidate, str) and candidate else model_id


def _google_model_id(name: object) -> str | None:
    if not isinstance(name, str) or not name:
        return None
    if "/models/" in name:
        return name.rsplit("/models/", 1)[1]
    if name.startswith("models/"):
        return name.removeprefix("models/")
    return name


def _is_openai_chat_model(model_id: str) -> bool:
    normalized = model_id.lower()
    if any(
        part in normalized
        for part in (
            "audio",
            "dall-e",
            "embedding",
            "image",
            "-live",
            "moderation",
            "realtime",
            "search",
            "tts",
            "transcribe",
            "whisper",
        )
    ):
        return False
    return normalized.startswith(("gpt-", "chatgpt-", "o1", "o3", "o4", "o5"))


async def _list_openai_sdk_models(
    client: object,
    *,
    limit: int = DISCOVERED_MODELS_LIMIT,
    chat_only: bool = False,
) -> list[AvailableModel]:
    models_page = await client.models.list()
    raw = getattr(models_page, "data", None) or []
    # Filter to chat-capable models
    filtered = []
    for m in raw:
        model_id = getattr(m, "id", None)
        if not isinstance(model_id, str) or not model_id:
            continue
        if chat_only and not _is_openai_chat_model(model_id):
            continue
        filtered.append(m)
    # Sort by creation time descending (newest first)
    filtered.sort(key=lambda m: getattr(m, "created", 0) or 0, reverse=True)
    return [
        AvailableModel(model_id=getattr(m, "id", ""), display_name=getattr(m, "id", ""))
        for m in filtered[:limit]
    ]


async def _list_anthropic_models(
    provider: AnthropicProvider,
    limit: int = DISCOVERED_MODELS_LIMIT,
) -> list[AvailableModel]:
    models_page = await provider.client.models.list()
    raw = getattr(models_page, "data", None) or []
    # Sort by creation time descending (newest first).
    # Anthropic's API already returns newest-first, but this is defensive.
    raw.sort(
        key=lambda m: getattr(m, "created_at", datetime.datetime.min),
        reverse=True,
    )
    return [
        AvailableModel(
            model_id=getattr(m, "id", ""),
            display_name=_display_name(
                getattr(m, "id", ""), getattr(m, "display_name", None)
            ),
        )
        for m in raw[:limit]
    ]


# Latest Gemini text/chat models as of July 2026 (stable first, then preview).
_GEMINI_LATEST_MODELS = [
    ("gemini-3.6-flash", "Gemini 3.6 Flash"),
    ("gemini-3.5-flash", "Gemini 3.5 Flash"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite"),
    ("gemini-3.1-pro-preview", "Gemini 3.1 Pro (Preview)"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash"),
]


async def _list_gemini_models(
    provider: GeminiProvider | VertexAIProvider,
    limit: int = DISCOVERED_MODELS_LIMIT,
) -> list[AvailableModel]:
    return [
        AvailableModel(model_id=mid, display_name=dname)
        for mid, dname in _GEMINI_LATEST_MODELS[:limit]
    ]


async def _check_google_credentials(provider: LLMProvider) -> None:
    """Calls Google, because the Gemini and Vertex AI model lists are built in."""
    if isinstance(provider, GeminiProvider):
        await provider.client.aio.models.list(config={"page_size": 1})
    elif isinstance(provider, VertexAIProvider):
        # Its own client, as a Claude model's client can't list anything. The project's
        # own models, so that the answer depends on the project and region.
        client = genai.Client(
            vertexai=True, project=provider.project_id, location=provider.region
        )
        await client.aio.models.list(config={"page_size": 1, "query_base": False})


async def _test_connection(
    provider_type: ProviderType, provider: LLMProvider
) -> list[AvailableModel]:
    await _check_google_credentials(provider)
    return await _list_provider_models(provider_type, provider, limit=1)


async def _list_bedrock_models(
    region_name: str | None,
    limit: int = DISCOVERED_MODELS_LIMIT,
) -> list[AvailableModel]:
    import boto3

    client = boto3.client("bedrock", region_name=region_name)
    response = await asyncio.to_thread(client.list_foundation_models)
    summaries = response.get("modelSummaries", [])
    entries: list[tuple[AvailableModel, object]] = []
    for summary in summaries:
        model_id = summary.get("modelId")
        if not isinstance(model_id, str) or not model_id:
            continue
        if not any(
            family in model_id.lower() for family in BedrockProvider.MODEL_FAMILIES
        ):
            continue
        lifecycle = summary.get("modelLifecycle") or {}
        start_time = lifecycle.get("startOfLifeTime") or datetime.datetime.min
        entries.append(
            (
                AvailableModel(
                    model_id=model_id,
                    display_name=_display_name(model_id, summary.get("modelName")),
                ),
                start_time,
            )
        )
    entries.sort(key=lambda e: e[1], reverse=True)
    return [e[0] for e in entries[:limit]]


async def _list_provider_models(
    provider_type: ProviderType,
    provider: LLMProvider,
    limit: int = DISCOVERED_MODELS_LIMIT,
) -> list[AvailableModel]:
    if provider_type == ProviderType.ANTHROPIC and isinstance(
        provider, AnthropicProvider
    ):
        return await _list_anthropic_models(provider, limit)
    if provider_type == ProviderType.OPENAI and isinstance(provider, OpenAIProvider):
        return await _list_openai_sdk_models(
            provider.client, limit=limit, chat_only=True
        )
    if provider_type == ProviderType.GEMINI and isinstance(provider, GeminiProvider):
        return await _list_gemini_models(provider, limit)
    if provider_type == ProviderType.OPENAI_COMPATIBLE and isinstance(
        provider, OpenAICompatibleProvider
    ):
        return await _list_openai_sdk_models(provider.client, limit=limit)
    if provider_type == ProviderType.BEDROCK and isinstance(provider, BedrockProvider):
        return await _list_bedrock_models(provider.region_name, limit)
    if provider_type == ProviderType.AZURE_FOUNDRY and isinstance(
        provider, AzureFoundryProvider
    ):
        return await _list_openai_sdk_models(provider._delegate.client, limit=limit)
    if provider_type == ProviderType.VERTEX_AI and isinstance(
        provider, VertexAIProvider
    ):
        return await _list_gemini_models(provider, limit)
    return []


async def _discover_models(provider_id: str) -> list[AvailableModel]:
    record = await _saved_provider(provider_id)
    try:
        provider = _build_provider(record)
        return await asyncio.wait_for(
            _list_provider_models(
                provider.provider_type, provider, limit=DISCOVERY_CATALOG_LIMIT
            ),
            timeout=30,
        )
    except Exception as e:
        logger.warning(f"List models: failed for {record.provider_type}: {e}")
        return []


@router.post(
    "/admin/providers/{provider_id}/models", response_model=ListProviderModelsResponse
)
async def list_provider_models(provider_id: str) -> ListProviderModelsResponse:
    """The few models to set up when a provider is added."""
    models = await _discover_models(provider_id)
    picked = load_tier_list().pick_starter_models(
        [(m.model_id, m.display_name) for m in models]
    )
    return ListProviderModelsResponse(models=[models[i] for i in picked])


@router.post(
    "/admin/providers/{provider_id}/models/catalog",
    response_model=ListProviderModelsResponse,
)
async def list_provider_model_catalog(provider_id: str) -> ListProviderModelsResponse:
    """Full model catalog for the admin model picker."""
    return ListProviderModelsResponse(models=await _discover_models(provider_id))


@router.post("/admin/providers/{provider_id}/test", response_model=TestModelResponse)
async def test_model_provider(provider_id: str) -> TestModelResponse:
    """Ask the provider for its models, to check its saved config."""
    record = await _saved_provider(provider_id)
    try:
        provider_type = ProviderType(record.provider_type)
        provider = _build_provider(record)
    except Exception as e:
        logger.warning(
            f"Test connection: failed to instantiate {record.provider_type}: {e}"
        )
        return TestModelResponse(
            ok=False,
            error=redact(f"Configuration error: {e}", record.config.get("apiKey")),
        )

    start = time.monotonic()
    try:
        models = await asyncio.wait_for(
            _test_connection(provider_type, provider),
            timeout=15,
        )
        latency = int((time.monotonic() - start) * 1000)
        return TestModelResponse(
            ok=True,
            provider=provider_type,
            model=models[0].model_id if models else None,
            latency_ms=latency,
        )
    except TimeoutError:
        url = record.config.get("apiUrl")
        address = (public_url(url) if url else None) or "The provider"
        return TestModelResponse(
            ok=False,
            error=f"{address} didn't answer within 15 seconds. Check the address, and that no firewall blocks it",
            detail="TimeoutError: no response within 15s",
            provider=provider_type,
        )
    except Exception as e:
        logger.warning(f"Test connection: {provider_type} failed: {e}")
        return _failure(record, e)


class TokenAllowanceUsage(BaseModel):
    providerId: str
    allowance: int
    used: int
    resetsAt: datetime.datetime


@router.get("/admin/token-allowances", response_model=list[TokenAllowanceUsage])
async def list_token_allowances() -> list[TokenAllowanceUsage]:
    """This month's token usage of every provider that has a monthly allowance."""
    resets_at = next_month_start(datetime.datetime.now(datetime.UTC), USAGE_TIMEZONE)
    return [
        TokenAllowanceUsage(
            providerId=a.provider_id,
            allowance=a.allowance,
            used=a.used,
            resetsAt=resets_at,
        )
        for a in await TokenAllowanceRepository().list_limited(USAGE_TIMEZONE)
    ]
