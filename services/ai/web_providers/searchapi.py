from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from provider_registry import (
    ProviderConfigError,
    ProviderMaintainer,
    ProviderSpec,
    ProviderTier,
)

from .base import (
    WebProviderError,
    WebSearchProvider,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
)
from .registry import API_KEY_AND_BASE_URL, web_search_providers

_MAX_SNIPPET_CHARS = 500
_NO_RESULTS_ERROR = "Google didn't return any results."


def _checked_key(api_key: str) -> str:
    # httpx repeats a malformed header value, key included, in its error.
    key = api_key.strip()
    if not key or not all("!" <= c <= "~" for c in key):
        raise ProviderConfigError("SearchApi API key is missing or malformed")
    return key


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _is_google_redirect(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.path == "/goto" and (host == "google.com" or host.endswith(".google.com"))


def _organic_rows(data: object) -> list[object]:
    if not isinstance(data, dict):
        raise WebProviderError("SearchApi search returned an unexpected response")
    error = data.get("error")
    if error == _NO_RESULTS_ERROR:
        return []
    if error:
        raise WebProviderError("SearchApi search failed: the API reported an error")
    rows = data.get("organic_results")
    if rows is None and isinstance(data.get("search_metadata"), dict):
        return []  # a completed search without organic results
    if not isinstance(rows, list):
        raise WebProviderError("SearchApi search returned an unexpected response")
    return rows


def _result(row: object) -> WebSearchResult | None:
    if not isinstance(row, dict):
        return None
    url, title = _text(row.get("link")), _text(row.get("title"))
    if url is None or title is None or not url.startswith(("https://", "http://")):
        return None
    site = _text(row.get("domain"))
    # Google hides some destinations behind google.com/goto, so name the site in the citation.
    if site and _is_google_redirect(url):
        title = f"{title} ({site})"
    snippet = _text(row.get("snippet"))
    return WebSearchResult(
        title=title,
        url=url,
        snippet=snippet[:_MAX_SNIPPET_CHARS] if snippet else None,
        published_date=_text(row.get("date")),
        source=site,
    )


class SearchApiSearchProvider(WebSearchProvider):
    provider_type = "searchapi"

    def __init__(self, api_key: str, base_url: str | None = None) -> None:
        self.api_key = _checked_key(api_key)
        self.base_url = (base_url or "https://www.searchapi.io").rstrip("/")
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))

    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        try:
            response = await self.client.get(
                f"{self.base_url}/api/v1/search",
                headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"},
                params={"engine": "google", "q": request.query},
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as e:
            raise WebProviderError(
                f"SearchApi search failed: HTTP {e.response.status_code}",
                status_code=e.response.status_code,
            ) from e
        except httpx.RequestError as e:
            raise WebProviderError(f"SearchApi search failed: {type(e).__name__}") from e
        except ValueError as e:
            raise WebProviderError("SearchApi search returned a response that is not JSON") from e

        rows = _organic_rows(data)
        results = [result for row in rows if (result := _result(row)) is not None]
        if rows and not results:
            raise WebProviderError("SearchApi search returned an unexpected response")
        return WebSearchResponse(
            query=request.query,
            results=results[: request.limit],
            provider=self.provider_type,
        )

    async def health_check(self) -> bool:
        try:
            response = await self.search(WebSearchRequest(query="connection test", limit=1))
            return bool(response.results)
        except Exception:
            return False


web_search_providers.register(
    ProviderSpec(
        provider_type="searchapi",
        label="SearchApi",
        description="Google organic results through SearchApi, US and English by default. Searches are kept in the account's search history.",
        fields=API_KEY_AND_BASE_URL,
        tier=ProviderTier.COMMUNITY,
        maintainer=ProviderMaintainer(
            name="Gabs Ferreira (SearchApi)", contact="https://github.com/gabsferreira"
        ),
        docs_url="https://www.searchapi.io/docs/google",
        factory=lambda config: SearchApiSearchProvider(
            api_key=config.require_str("apiKey"), base_url=config.optional_str("baseUrl")
        ),
    )
)
