from __future__ import annotations

from provider_registry import FieldType, ProviderField, ProviderKind, ProviderRegistry

from .base import WebFetchProvider, WebSearchProvider

web_search_providers: ProviderRegistry[WebSearchProvider] = ProviderRegistry(
    ProviderKind.WEB_SEARCH
)
web_fetch_providers: ProviderRegistry[WebFetchProvider] = ProviderRegistry(ProviderKind.WEB_FETCH)

API_KEY_FIELD = ProviderField(key="apiKey", label="API Key", type=FieldType.SECRET, required=True)
BASE_URL_FIELD = ProviderField(
    key="baseUrl",
    label="Base URL",
    type=FieldType.URL,
    placeholder="Provider default",
)
API_KEY_AND_BASE_URL = (API_KEY_FIELD, BASE_URL_FIELD)
