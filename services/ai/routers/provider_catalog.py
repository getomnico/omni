"""Provider catalog: lists pluggable providers and validates their configs for the settings UI."""

import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import EmbeddingProvidersRepository
from embeddings import (
    EmbeddingProvider,
    create_embedding_provider,
    embedding_providers,
)
from outbound import connection_failure_message
from provider_registry import (
    ConfigValue,
    FieldType,
    ProviderConfigError,
    ProviderKind,
    ProviderRegistry,
    ProviderSpec,
    ProviderTier,
)
from web_providers import WebFetchProvider, WebSearchProvider
from web_providers.registry import web_fetch_providers, web_search_providers

router = APIRouter(prefix="/provider-catalog", tags=["provider-catalog"])
logger = logging.getLogger(__name__)

_REGISTRIES: dict[
    ProviderKind,
    ProviderRegistry[EmbeddingProvider]
    | ProviderRegistry[WebSearchProvider]
    | ProviderRegistry[WebFetchProvider],
] = {
    ProviderKind.EMBEDDING: embedding_providers,
    ProviderKind.WEB_SEARCH: web_search_providers,
    ProviderKind.WEB_FETCH: web_fetch_providers,
}


class ProviderFieldOut(BaseModel):
    key: str
    label: str
    type: FieldType
    required: bool
    default: str | int | None
    placeholder: str | None
    help: str | None


class ProviderMaintainerOut(BaseModel):
    name: str
    contact: str


class ProviderSpecOut(BaseModel):
    provider_type: str
    label: str
    description: str
    tier: ProviderTier
    featured: bool
    maintainer: ProviderMaintainerOut | None
    docs_url: str | None
    setup_notice: str | None
    fields: list[ProviderFieldOut]


class ValidateConfigRequest(BaseModel):
    config: dict[str, ConfigValue]
    existing_config: dict[str, ConfigValue] | None = None


class ValidateConfigResponse(BaseModel):
    ok: bool
    error: str | None = None
    config: dict[str, ConfigValue] | None = None


class TestConnectionResponse(BaseModel):
    ok: bool
    error: str | None = None


def _spec_out(spec: ProviderSpec) -> ProviderSpecOut:
    return ProviderSpecOut(
        provider_type=spec.provider_type,
        label=spec.label,
        description=spec.description,
        tier=spec.tier,
        featured=spec.featured,
        maintainer=(
            ProviderMaintainerOut(
                name=spec.maintainer.name, contact=spec.maintainer.contact
            )
            if spec.maintainer
            else None
        ),
        docs_url=spec.docs_url,
        setup_notice=spec.setup_notice,
        fields=[
            ProviderFieldOut(
                key=f.key,
                label=f.label,
                type=f.type,
                required=f.required,
                default=f.default,
                placeholder=f.placeholder,
                help=f.help,
            )
            for f in spec.fields
        ],
    )


@router.get("/{kind}", response_model=list[ProviderSpecOut])
async def list_providers(kind: ProviderKind) -> list[ProviderSpecOut]:
    return [_spec_out(spec) for spec in _REGISTRIES[kind].specs()]


@router.post("/{kind}/{provider_type}/validate", response_model=ValidateConfigResponse)
async def validate_config(
    kind: ProviderKind, provider_type: str, body: ValidateConfigRequest
) -> ValidateConfigResponse:
    try:
        spec = _REGISTRIES[kind].get(provider_type)
    except ProviderConfigError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    try:
        config = spec.normalize_config(body.config, body.existing_config)
        spec.build(config)
    except ValueError as e:
        return ValidateConfigResponse(ok=False, error=str(e))

    return ValidateConfigResponse(ok=True, config=config)


@router.post(
    "/embedding/saved/{provider_id}/test", response_model=TestConnectionResponse
)
async def test_embedding_provider(provider_id: str) -> TestConnectionResponse:
    """Embeds a few words with a saved provider. Callers never send an address.

    This includes deleted rows: the web app saves a config as one to test it
    before the provider is added or changed.
    """
    record = await EmbeddingProvidersRepository().get(provider_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    try:
        provider = create_embedding_provider(record.provider_type, record.config)
        chunks = await asyncio.wait_for(
            provider.generate_embeddings("connection test", "query", None, "none"),
            timeout=60,
        )
        if not chunks:
            raise RuntimeError("Provider returned no embeddings")
    except Exception as e:
        logger.info(
            "Connection test failed for embedding provider %s: %s", provider_id, e
        )
        return TestConnectionResponse(ok=False, error=connection_failure_message(e))
    return TestConnectionResponse(ok=True)
