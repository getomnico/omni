from __future__ import annotations

import httpx

from provider_registry import (
    ProviderConfigError,
    ProviderMaintainer,
    ProviderSpec,
    ProviderTier,
)

from .base import (
    FetchedWebPage,
    WebFetchProvider,
    WebProviderError,
    WebSearchProvider,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
)
from .registry import API_KEY_AND_BASE_URL, web_fetch_providers, web_search_providers

_MAX_QUERY_CHARS = 2000  # TinyFish Search rejects longer queries
_MAX_SNIPPET_CHARS = 500
_CLIENT_HEADERS = {"X-TF-Client-Name": "omni"}
_MAINTAINER = ProviderMaintainer(name="TinyFish", contact="https://github.com/KeithZhai")
_DOCS_URL = "https://docs.tinyfish.ai"


_PER_URL_TIMEOUT_MS = 45000  # below the 60 s client timeout


def _checked_key(api_key: object) -> str:
    # httpx echoes a malformed header value, key included, in its error.
    key = api_key.strip() if isinstance(api_key, str) else ""
    if not key or not all("!" <= c <= "~" for c in key):
        raise ProviderConfigError("TinyFish API key is missing or malformed")
    return key


def _headers(api_key: str) -> dict[str, str]:
    return {"X-API-Key": api_key, "Accept": "application/json", **_CLIENT_HEADERS}


class TinyFishSearchProvider(WebSearchProvider):
    provider_type = "tinyfish"

    def __init__(self, api_key: str, base_url: str | None = None) -> None:
        self.api_key = _checked_key(api_key)
        self.base_url = (base_url or "https://api.search.tinyfish.ai").rstrip("/")
        # Redirects are refused so the key header never reaches another host.
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=5.0), follow_redirects=False
        )

    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        try:
            response = await self.client.get(
                f"{self.base_url}/",
                headers=_headers(self.api_key),
                params={"query": request.query[:_MAX_QUERY_CHARS]},
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as e:
            raise WebProviderError(
                f"TinyFish search failed: HTTP {e.response.status_code}",
                status_code=e.response.status_code,
            ) from e
        except httpx.RequestError as e:
            raise WebProviderError(f"TinyFish search failed: {type(e).__name__}") from None
        except ValueError as e:
            raise WebProviderError("TinyFish search returned a response that is not JSON") from e

        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise WebProviderError("TinyFish search returned an unexpected response")
        results: list[WebSearchResult] = []
        for item in items:
            if len(results) >= request.limit:
                break
            if not isinstance(item, dict):
                continue
            url, title = item.get("url"), item.get("title")
            if not isinstance(url, str) or not url or not isinstance(title, str) or not title:
                continue
            snippet = item.get("snippet")
            date = item.get("date")
            site = item.get("site_name")
            results.append(
                WebSearchResult(
                    title=title,
                    url=url,
                    snippet=snippet[:_MAX_SNIPPET_CHARS]
                    if isinstance(snippet, str) and snippet
                    else None,
                    published_date=date if isinstance(date, str) and date else None,
                    source=site if isinstance(site, str) and site else None,
                )
            )
        return WebSearchResponse(query=request.query, results=results, provider=self.provider_type)

    async def health_check(self) -> bool:
        try:
            response = await self.search(WebSearchRequest(query="connection test", limit=1))
            return bool(response.results)
        except Exception:
            return False


class TinyFishFetchProvider(WebFetchProvider):
    provider_type = "tinyfish"

    def __init__(self, api_key: str, base_url: str | None = None) -> None:
        self.api_key = _checked_key(api_key)
        self.base_url = (base_url or "https://api.fetch.tinyfish.ai").rstrip("/")
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=5.0), follow_redirects=False
        )

    async def fetch(self, url: str) -> FetchedWebPage:
        try:
            response = await self.client.post(
                f"{self.base_url}/",
                headers={**_headers(self.api_key), "Content-Type": "application/json"},
                json={
                    "urls": [url],
                    "format": "markdown",
                    "per_url_timeout_ms": _PER_URL_TIMEOUT_MS,
                },
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as e:
            raise WebProviderError(
                f"TinyFish fetch failed: HTTP {e.response.status_code}",
                status_code=e.response.status_code,
            ) from e
        except httpx.RequestError as e:
            raise WebProviderError(f"TinyFish fetch failed: {type(e).__name__}") from None
        except ValueError as e:
            raise WebProviderError("TinyFish fetch returned a response that is not JSON") from e
        if not isinstance(data, dict):
            raise WebProviderError("TinyFish fetch returned an unexpected response")

        results = data.get("results")
        item = (
            next((r for r in results if isinstance(r, dict)), None)
            if isinstance(results, list)
            else None
        )
        if item is None:
            errors = data.get("errors")
            first = (
                next((e for e in errors if isinstance(e, dict)), {})
                if isinstance(errors, list)
                else {}
            )
            error = first.get("error")
            reason = error if isinstance(error, str) and error else "no content"
            raise WebProviderError(f"TinyFish fetch failed: {reason[:200]}")
        content = item.get("text")
        if not isinstance(content, str) or not content:
            raise WebProviderError("TinyFish returned empty content for URL")
        final_url = item.get("final_url") or item.get("url")
        title = item.get("title")
        description = item.get("description")
        return FetchedWebPage(
            url=final_url if isinstance(final_url, str) and final_url else url,
            title=title if isinstance(title, str) else None,
            content=content,
            description=description if isinstance(description, str) else None,
            content_type="text/markdown",
        )

    async def health_check(self) -> bool:
        return True


web_search_providers.register(
    ProviderSpec(
        provider_type="tinyfish",
        label="TinyFish",
        description="Ranked web results with titles, URLs and snippets (US results by default). TinyFish may log queries and use them to improve its service.",
        fields=API_KEY_AND_BASE_URL,
        tier=ProviderTier.COMMUNITY,
        maintainer=_MAINTAINER,
        docs_url=_DOCS_URL,
        factory=lambda config: TinyFishSearchProvider(
            api_key=config.require_str("apiKey"), base_url=config.optional_str("baseUrl")
        ),
    )
)

web_fetch_providers.register(
    ProviderSpec(
        provider_type="tinyfish",
        label="TinyFish",
        description="Page text as markdown. TinyFish may log fetched URLs and use them to improve its service.",
        fields=API_KEY_AND_BASE_URL,
        tier=ProviderTier.COMMUNITY,
        maintainer=_MAINTAINER,
        docs_url=_DOCS_URL,
        factory=lambda config: TinyFishFetchProvider(
            api_key=config.require_str("apiKey"), base_url=config.optional_str("baseUrl")
        ),
    )
)
