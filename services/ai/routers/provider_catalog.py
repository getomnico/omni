"""Provider catalog: lists pluggable providers and validates their configs for the settings UI."""

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from embeddings import EmbeddingProvider, embedding_providers
from provider_registry import (
    ConfigValue,
    FieldType,
    ProviderConfigError,
    ProviderKind,
    ProviderRegistry,
    ProviderSpec,
    ProviderTier,
)
from web_providers import WebFetchProvider, WebSearchProvider, WebSearchRequest
from web_providers.registry import web_fetch_providers, web_search_providers

router = APIRouter(prefix="/provider-catalog", tags=["provider-catalog"])
logger = logging.getLogger(__name__)

AnyProvider = EmbeddingProvider | WebSearchProvider | WebFetchProvider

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
    test_connection: bool = False


class ValidateConfigResponse(BaseModel):
    ok: bool
    error: str | None = None
    config: dict[str, ConfigValue] | None = None


def _spec_out(spec: ProviderSpec) -> ProviderSpecOut:
    return ProviderSpecOut(
        provider_type=spec.provider_type,
        label=spec.label,
        description=spec.description,
        tier=spec.tier,
        featured=spec.featured,
        maintainer=(
            ProviderMaintainerOut(name=spec.maintainer.name, contact=spec.maintainer.contact)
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


async def _check_connection(provider: AnyProvider) -> None:
    if isinstance(provider, EmbeddingProvider):
        chunks = await provider.generate_embeddings("connection test", "query", None, "none")
        if not chunks:
            raise RuntimeError("Provider returned no embeddings")
    elif isinstance(provider, WebSearchProvider):
        await provider.search(WebSearchRequest(query="connection test", limit=1))
    else:
        await provider.fetch("https://example.com")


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
        provider = spec.build(config)
    except ValueError as e:
        return ValidateConfigResponse(ok=False, error=str(e))

    if body.test_connection:
        try:
            await _check_connection(provider)
        except Exception as e:
            logger.info(
                "Connection test failed for %s provider '%s': %s", kind.value, provider_type, e
            )
            return ValidateConfigResponse(ok=False, error=f"Connection failed: {e}")

    return ValidateConfigResponse(ok=True, config=config)
