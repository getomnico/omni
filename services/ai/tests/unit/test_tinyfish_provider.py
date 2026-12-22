from __future__ import annotations

import json

import pytest
import respx
from httpx import Response

from web_providers import WebProviderError, WebSearchRequest, create_web_search_provider
from web_providers.registry import web_fetch_providers, web_search_providers
from web_providers.tinyfish import TinyFishFetchProvider, TinyFishSearchProvider

pytestmark = pytest.mark.unit

SEARCH_URL = "https://api.search.tinyfish.ai/"
FETCH_URL = "https://api.fetch.tinyfish.ai/"


@pytest.mark.asyncio
@respx.mock
async def test_search_request_and_mapping():
    route = respx.get(SEARCH_URL).mock(
        return_value=Response(
            200,
            json={
                "query": "q",
                "results": [
                    {
                        "position": 1,
                        "site_name": "Example",
                        "title": "Result",
                        "url": "https://example.com",
                        "snippet": "x" * 800,
                        "date": "2026-12-01",
                    },
                    {"position": 2, "title": "", "url": "https://example.org"},
                    {"position": 3, "title": "No URL", "url": None},
                    {"position": 4, "title": 5, "url": "https://bad.example"},
                    "not a row",
                    {"position": 5, "title": "Second", "url": "https://example.net"},
                    {"position": 6, "title": "Third", "url": "https://example.info"},
                ],
                "total_results": 6,
                "page": 0,
            },
        )
    )
    provider = TinyFishSearchProvider(api_key="secret-key")

    response = await provider.search(WebSearchRequest(query="what is " + "q" * 2500, limit=2))

    request = route.calls.last.request
    assert request.headers["X-API-Key"] == "secret-key"
    assert request.headers["X-TF-Client-Name"] == "omni"
    assert len(request.url.params["query"]) == 2000
    assert "secret-key" not in str(request.url)
    assert [r.url for r in response.results] == ["https://example.com", "https://example.net"]
    first = response.results[0]
    assert first.snippet is not None and len(first.snippet) == 500
    assert (first.published_date, first.source) == ("2026-12-01", "Example")
    assert response.results[1].snippet is None
    assert response.provider == "tinyfish"


@pytest.mark.asyncio
@respx.mock
async def test_search_base_url_override():
    route = respx.get("https://proxy.example/").mock(
        return_value=Response(200, json={"results": []})
    )
    provider = TinyFishSearchProvider(api_key="key", base_url="https://proxy.example/")

    response = await provider.search(WebSearchRequest(query="q"))

    assert route.called and response.results == []


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("status", [401, 429, 500, 302])
async def test_search_http_error_keeps_status_and_hides_key(status):
    headers = {"location": "https://elsewhere.example/"} if status == 302 else None
    respx.get(SEARCH_URL).mock(
        return_value=Response(status, json={"error": "bad key"}, headers=headers)
    )
    elsewhere = respx.get("https://elsewhere.example/").mock(
        return_value=Response(200, json={"results": []})
    )
    provider = TinyFishSearchProvider(api_key="secret-key")

    with pytest.raises(WebProviderError) as exc:
        await provider.search(WebSearchRequest(query="query", limit=1))

    assert exc.value.status_code == status
    assert "secret-key" not in exc.value.message
    assert not elsewhere.called


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("body", [{"detail": "proxy page"}, {"results": "nope"}, ["list"]])
async def test_search_unexpected_body_is_an_error(body):
    respx.get(SEARCH_URL).mock(return_value=Response(200, json=body))
    provider = TinyFishSearchProvider(api_key="key")

    with pytest.raises(WebProviderError, match="unexpected response"):
        await provider.search(WebSearchRequest(query="q"))


@pytest.mark.asyncio
@respx.mock
async def test_search_non_json_body_is_an_error():
    respx.get(SEARCH_URL).mock(return_value=Response(200, text="<html>proxy</html>"))
    provider = TinyFishSearchProvider(api_key="key")

    with pytest.raises(WebProviderError, match="not JSON"):
        await provider.search(WebSearchRequest(query="q"))


@pytest.mark.asyncio
@respx.mock
async def test_fetch_request_and_mapping():
    route = respx.post(FETCH_URL).mock(
        return_value=Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.com",
                        "final_url": "https://www.example.com/",
                        "title": "Example",
                        "description": "Desc",
                        "text": "# Body",
                    }
                ],
                "errors": [],
            },
        )
    )
    provider = TinyFishFetchProvider(api_key="key")

    page = await provider.fetch("https://example.com")

    request = route.calls.last.request
    assert request.headers["X-API-Key"] == "key"
    assert request.headers["X-TF-Client-Name"] == "omni"
    assert json.loads(request.content) == {
        "urls": ["https://example.com"],
        "format": "markdown",
        "per_url_timeout_ms": 45000,
    }
    assert (page.url, page.title, page.content, page.description) == (
        "https://www.example.com/",
        "Example",
        "# Body",
        "Desc",
    )
    assert page.content_type == "text/markdown"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_reports_the_per_url_error():
    respx.post(FETCH_URL).mock(
        return_value=Response(
            200,
            json={
                "results": [],
                "errors": [{"url": "https://x.example", "error": "timeout", "status": 504}],
            },
        )
    )
    provider = TinyFishFetchProvider(api_key="key")

    with pytest.raises(WebProviderError) as exc:
        await provider.fetch("https://x.example")

    assert exc.value.message == "TinyFish fetch failed: timeout"
    # 504 is the target site's status, not TinyFish's, so it is not reported as one.
    assert exc.value.status_code is None


@pytest.mark.asyncio
@respx.mock
async def test_fetch_empty_text_and_http_error():
    respx.post(FETCH_URL).mock(
        return_value=Response(200, json={"results": [{"url": "u", "text": ""}]})
    )
    provider = TinyFishFetchProvider(api_key="key")
    with pytest.raises(WebProviderError, match="empty content"):
        await provider.fetch("https://example.com")

    respx.post(FETCH_URL).mock(return_value=Response(402, json={"error": "x"}))
    with pytest.raises(WebProviderError) as exc:
        await provider.fetch("https://example.com")
    assert exc.value.status_code == 402


def test_registered_as_community_with_maintainer_and_requires_key():
    assert isinstance(
        create_web_search_provider("tinyfish", {"apiKey": "key"}), TinyFishSearchProvider
    )
    with pytest.raises(ValueError):
        create_web_search_provider("tinyfish", {})
    for registry in (web_search_providers, web_fetch_providers):
        spec = next(s for s in registry.specs() if s.provider_type == "tinyfish")
        assert spec.tier.value == "community"
        assert spec.maintainer is not None and spec.maintainer.name == "TinyFish"
        assert not spec.featured
        assert len(spec.description) <= 140
        assert "http" not in spec.description


@pytest.mark.parametrize("key", ["tf-SECRET\rKEY", "tf-SECRET\nKEY", "tf-SECRÉTKEY", 12345, ""])
@pytest.mark.parametrize("provider_cls", [TinyFishSearchProvider, TinyFishFetchProvider])
def test_malformed_key_is_rejected_without_echoing_it(provider_cls, key):
    with pytest.raises(WebProviderError, match="malformed") as excinfo:
        provider_cls(api_key=key)
    assert "SECRET" not in str(excinfo.value) and "12345" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
@respx.mock
async def test_key_whitespace_is_stripped():
    route = respx.get(SEARCH_URL).mock(return_value=Response(200, json={"results": []}))
    await TinyFishSearchProvider(api_key=" key\n").search(WebSearchRequest(query="q", limit=1))
    assert route.calls.last.request.headers["X-API-Key"] == "key"
