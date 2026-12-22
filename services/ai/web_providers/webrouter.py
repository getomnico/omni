from __future__ import annotations

from collections.abc import Callable
from typing import Any

from provider_registry import ProviderMaintainer, ProviderSpec, ProviderTier

from .base import (
    WebProviderError,
    WebSearchProvider,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
)
from .registry import web_search_providers


def _default_router_factory() -> Any:
    from web_router import AsyncWebRouter

    # use_environment=False: never read provider API keys from the environment,
    # so this provider stays keyless even if other *_API_KEY variables are set.
    return AsyncWebRouter(use_environment=False)


class WebRouterSearchProvider(WebSearchProvider):
    """Keyless web search through WebRouter (https://github.com/Nimbleway/webrouter).

    WebRouter tries the free tiers of several search providers in order until
    one answers. Each query goes to the providers it tries.
    """

    provider_type = "webrouter"

    def __init__(
        self,
        timeout: float = 20.0,
        router_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.timeout = timeout
        self._router_factory = router_factory or _default_router_factory
        self._router: Any = None

    def _get_router(self) -> Any:
        if self._router is None:
            self._router = self._router_factory()
        return self._router

    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        try:
            response = await self._get_router().search(
                request.query,
                max_results=request.limit,
                timeout=self.timeout,
                data_apis=False,
            )
        except Exception as e:
            raise WebProviderError(f"WebRouter search failed: {e}") from e

        results: list[WebSearchResult] = []
        for item in response.results[: request.limit]:
            if not item.url or not item.title:
                continue
            results.append(
                WebSearchResult(
                    title=item.title,
                    url=item.url,
                    snippet=item.description[:500] if item.description else None,
                )
            )
        return WebSearchResponse(query=request.query, results=results, provider=self.provider_type)

    async def health_check(self) -> bool:
        try:
            response = await self.search(WebSearchRequest(query="connection test", limit=1))
            return bool(response.results)
        except Exception:
            return False


web_search_providers.register(
    ProviderSpec(
        provider_type="webrouter",
        label="WebRouter",
        description=(
            "Keyless web search that tries providers' free tiers in order, Nimble first. "
            "Queries go to each provider it tries, under its terms."
        ),
        tier=ProviderTier.COMMUNITY,
        maintainer=ProviderMaintainer(name="Luka Alughishvili", contact="https://github.com/lukaa-ops"),
        docs_url="https://github.com/Nimbleway/webrouter",
        factory=lambda config: WebRouterSearchProvider(),
    )
)
