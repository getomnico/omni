from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

from provider_registry import ProviderTier
from web_providers import WebProviderError, WebSearchRequest, create_web_search_provider
from web_providers.registry import web_search_providers
from web_providers.webrouter import WebRouterSearchProvider, _default_router_factory


class _FakeRouter:
    def __init__(self, results=None, error: Exception | None = None):
        self.results = results or []
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    async def search(self, query, **kwargs):
        self.calls.append((query, kwargs))
        if self.error:
            raise self.error
        return SimpleNamespace(provider="nimble", results=self.results)


def _item(url, title="T", description="D"):
    return SimpleNamespace(url=url, title=title, description=description)


@pytest.mark.asyncio
async def test_webrouter_search_maps_results():
    router = _FakeRouter(
        [
            _item("https://a.example", "A", "x" * 600),
            _item("", "no url"),
            _item("https://b.example", "", "no title"),
            _item("https://c.example", "C", ""),
        ]
    )
    provider = WebRouterSearchProvider(router_factory=lambda: router)

    response = await provider.search(WebSearchRequest(query="python", limit=5))

    assert router.calls == [("python", {"max_results": 5, "timeout": 20.0, "data_apis": False})]
    assert response.provider == "webrouter"
    assert [(r.title, r.url, r.snippet) for r in response.results] == [
        ("A", "https://a.example", "x" * 500),
        ("C", "https://c.example", None),
    ]


@pytest.mark.asyncio
async def test_webrouter_router_is_built_once():
    built = []

    def factory():
        built.append(1)
        return _FakeRouter([_item("https://a.example")])

    provider = WebRouterSearchProvider(router_factory=factory)
    await provider.search(WebSearchRequest(query="a"))
    await provider.search(WebSearchRequest(query="b"))

    assert len(built) == 1


@pytest.mark.asyncio
async def test_webrouter_search_error_raises_provider_error():
    provider = WebRouterSearchProvider(router_factory=lambda: _FakeRouter(error=RuntimeError("down")))

    with pytest.raises(WebProviderError, match="WebRouter search failed"):
        await provider.search(WebSearchRequest(query="python"))
    assert await provider.health_check() is False


def test_default_router_is_keyless(monkeypatch):
    calls = {}

    class FakeAsyncWebRouter:
        def __init__(self, **kwargs):
            calls["kwargs"] = kwargs

    monkeypatch.setitem(sys.modules, "web_router", types.SimpleNamespace(AsyncWebRouter=FakeAsyncWebRouter))
    monkeypatch.setenv("TAVILY_API_KEY", "should-not-be-used")

    _default_router_factory()

    assert calls["kwargs"] == {"use_environment": False}


def test_factory_creates_webrouter_without_config():
    assert isinstance(create_web_search_provider("webrouter", {}), WebRouterSearchProvider)


def test_webrouter_spec_is_community_with_maintainer():
    spec = next(s for s in web_search_providers.specs() if s.provider_type == "webrouter")
    spec.validate()
    assert spec.tier == ProviderTier.COMMUNITY
    assert spec.maintainer is not None
    assert spec.fields == ()
