from __future__ import annotations

import pytest
import respx
from httpx import ConnectError, Response

from web_providers import WebProviderError, WebSearchRequest, create_web_search_provider
from web_providers.registry import web_search_providers
from web_providers.searchapi import SearchApiSearchProvider

pytestmark = pytest.mark.unit

SEARCH_URL = "https://www.searchapi.io/api/v1/search"
DONE = {"status": "Success"}


async def _search(limit: int = 5):
    return await SearchApiSearchProvider(api_key="secret-key").search(
        WebSearchRequest(query="omni docs", limit=limit)
    )


@respx.mock
async def test_request_and_mapping():
    route = respx.get(SEARCH_URL).mock(
        return_value=Response(
            200,
            json={
                "search_metadata": DONE,
                "organic_results": [
                    {
                        "title": "Result",
                        "link": "https://docs.example.com/a",
                        "domain": "docs.example.com",
                        "snippet": "x" * 800,
                        "date": "Dec 1, 2026",
                    },
                    {"title": "No link"},
                    {"title": "Script", "link": "javascript:alert(1)"},
                    "not a row",
                    {
                        "title": "Hidden",
                        "link": "https://www.google.com/goto?url=CAES",
                        "domain": "blog.example.org",
                    },
                    {"title": "Unnamed", "link": "https://www.google.com/goto?url=CAET"},
                    {"title": "Over the limit", "link": "https://example.net"},
                ],
            },
        )
    )

    response = await _search(limit=3)

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer secret-key"
    assert dict(request.url.params) == {"engine": "google", "q": "omni docs"}
    first, hidden, unnamed = response.results
    assert (first.title, first.url) == ("Result", "https://docs.example.com/a")
    assert first.snippet is not None and len(first.snippet) == 500
    assert (first.published_date, first.source) == ("Dec 1, 2026", "docs.example.com")
    assert (hidden.title, hidden.url) == (
        "Hidden (blog.example.org)",
        "https://www.google.com/goto?url=CAES",
    )
    assert (unnamed.title, unnamed.source, unnamed.snippet) == ("Unnamed", None, None)
    assert response.provider == "searchapi"


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        {"search_metadata": DONE, "error": "Google didn't return any results."},
        {"search_metadata": DONE},
        {"search_metadata": DONE, "organic_results": []},
    ],
)
async def test_no_results_is_not_an_error(body):
    respx.get(SEARCH_URL).mock(return_value=Response(200, json=body))

    assert (await _search()).results == []


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        {"organic_results": "nope"},
        {"organic_results": [{"title": "No link"}]},
        {"search_metadata": DONE, "error": "Something broke for secret-key"},
        {"search_metadata": DONE, "error": {"code": 1}},
    ],
)
async def test_unexpected_body_is_an_error(body):
    respx.get(SEARCH_URL).mock(return_value=Response(200, json=body))

    with pytest.raises(WebProviderError) as exc:
        await _search()

    assert "secret-key" not in exc.value.message


@respx.mock
async def test_non_json_body_is_an_error():
    respx.get(SEARCH_URL).mock(return_value=Response(200, text="<html>proxy</html>"))

    with pytest.raises(WebProviderError, match="not JSON"):
        await _search()


@respx.mock
@pytest.mark.parametrize("status", [302, 401, 429, 500])
async def test_http_error_keeps_the_status(status):
    respx.get(SEARCH_URL).mock(return_value=Response(status, json={"error": "secret-key"}))

    with pytest.raises(WebProviderError) as exc:
        await _search()

    assert exc.value.status_code == status
    assert "secret-key" not in exc.value.message


@respx.mock
async def test_network_error():
    respx.get(SEARCH_URL).mock(side_effect=ConnectError("boom"))

    with pytest.raises(WebProviderError, match="ConnectError"):
        await _search()


@respx.mock
async def test_base_url_override():
    route = respx.get("https://proxy.example/api/v1/search").mock(
        return_value=Response(200, json={"search_metadata": DONE})
    )
    provider = create_web_search_provider(
        "searchapi", {"apiKey": " key\n", "baseUrl": "https://proxy.example/"}
    )

    await provider.search(WebSearchRequest(query="q"))

    assert route.calls.last.request.headers["Authorization"] == "Bearer key"


@pytest.mark.parametrize("key", ["SECRET\nKEY", "SECRET KEY", "SECRÉT", " "])
def test_malformed_key_is_rejected_without_repeating_it(key):
    with pytest.raises(ValueError, match="malformed") as exc:
        SearchApiSearchProvider(api_key=key)

    assert "SECR" not in str(exc.value)


def test_registered_as_community_provider():
    with pytest.raises(ValueError):
        create_web_search_provider("searchapi", {})
    spec = web_search_providers.get("searchapi")
    assert spec.tier.value == "community" and spec.maintainer is not None
