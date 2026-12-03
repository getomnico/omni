from __future__ import annotations

import httpx

from .base import WebProviderError, WebSearchProvider, WebSearchRequest, WebSearchResponse, WebSearchResult

MAX_RESULTS = 20


class SpecStreamSearchProvider(WebSearchProvider):
    provider_type = "specstream"

    def __init__(self, api_key: str, base_url: str | None = None) -> None:
        self.api_key = api_key
        self.base_url = (base_url or "https://api.specstream.ai/v1").rstrip("/")
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0))

    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        num = max(1, min(request.limit, MAX_RESULTS))
        try:
            response = await self.client.get(
                f"{self.base_url}/web-search",
                headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"},
                params={"q": request.query, "num": num, "speed": "fast"},
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as e:
            message = f"SpecStream search failed: HTTP {e.response.status_code}"
            detail = _error_message(e.response)
            if detail:
                message = f"{message}: {detail}"
            raise WebProviderError(message, status_code=e.response.status_code) from e
        except httpx.RequestError as e:
            raise WebProviderError(f"SpecStream search failed: {e}") from e

        payload = data.get("data")
        if not isinstance(payload, dict):
            raise WebProviderError("SpecStream search failed: response has no data object")

        results: list[WebSearchResult] = []
        for item in (payload.get("sources") or [])[:num]:
            url = item.get("url")
            title = item.get("title")
            if not url or not title:
                continue
            snippet = item.get("snippet")
            if not snippet:
                highlights = [h for h in item.get("highlights") or [] if isinstance(h, str) and h]
                snippet = " ".join(highlights) or None
            results.append(
                WebSearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    published_date=item.get("published"),
                )
            )
        return WebSearchResponse(query=request.query, results=results, provider=self.provider_type)

    async def health_check(self) -> bool:
        try:
            response = await self.search(WebSearchRequest(query="connection test", limit=1))
            return bool(response.results)
        except Exception:
            return False


def _error_message(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return error["message"]
    return None
