"""SearchToolHandler: identity forwarded to the searcher and failure reporting."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from tools.registry import ToolContext
from tools.search_handler import SearchToolHandler
from tools.searcher_client import (
    Document,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

pytestmark = pytest.mark.unit


def _handler(response: SearchResponse | Exception):
    searcher = AsyncMock()
    if isinstance(response, Exception):
        searcher.handle.side_effect = response
    else:
        searcher.handle.return_value = response
    return SearchToolHandler(searcher), searcher


def _sent_request(searcher: AsyncMock) -> SearchRequest:
    searcher.handle.assert_awaited_once()
    return searcher.handle.await_args.args[0]


def _empty_response() -> SearchResponse:
    return SearchResponse(results=[], total_count=0, query_time_ms=1)


@pytest.mark.asyncio
async def test_user_search_sends_user_identity_without_admin_access():
    handler, searcher = _handler(_empty_response())

    await handler.execute(
        "search",
        {"query": "roadmap"},
        ToolContext(chat_id="c1", user_id="u1", user_email="u1@example.com"),
    )

    request = _sent_request(searcher)
    assert request.user_id == "u1"
    assert request.user_email == "u1@example.com"
    assert request.admin_access is False


@pytest.mark.asyncio
async def test_org_agent_search_requests_admin_access_instead_of_a_user():
    """The searcher rejects requests with neither identity nor admin_access,
    so org agents (no user, permission checks skipped) must ask for it."""
    handler, searcher = _handler(_empty_response())

    await handler.execute(
        "search",
        {"query": "roadmap"},
        ToolContext(chat_id="run-1", user_id=None, skip_permission_check=True),
    )

    request = _sent_request(searcher)
    assert request.admin_access is True
    assert request.user_id is None
    assert request.user_email is None


@pytest.mark.asyncio
async def test_searcher_failure_is_an_error_not_an_empty_result():
    handler, _ = _handler(RuntimeError("Searcher API call failed: 500"))

    result = await handler.execute(
        "search",
        {"query": "roadmap"},
        ToolContext(chat_id="c1", user_id="u1", user_email="u1@example.com"),
    )

    assert result.is_error
    assert "Searcher API call failed: 500" in result.content[0]["text"]


@pytest.mark.asyncio
async def test_results_are_returned_when_the_searcher_succeeds():
    response = SearchResponse(
        results=[
            SearchResult(
                document=Document(
                    id="d1",
                    title="Q3 roadmap",
                    content_type="document",
                    url="https://example.com/d1",
                ),
                highlights=["the roadmap"],
                source_type="google_drive",
            )
        ],
        total_count=1,
        query_time_ms=3,
    )
    handler, _ = _handler(response)

    result = await handler.execute(
        "search",
        {"query": "roadmap"},
        ToolContext(chat_id="c1", user_id="u1", user_email="u1@example.com"),
    )

    assert not result.is_error
    assert any(block["type"] == "search_result" for block in result.content)


@pytest.mark.asyncio
async def test_results_carry_the_document_content_type():
    response = SearchResponse(
        results=[
            SearchResult(
                document=Document(
                    id="d1",
                    title="Quarterly numbers",
                    content_type="email_thread",
                    url=None,
                ),
                highlights=["Revenue grew"],
                source_type="imap",
            )
        ],
        total_count=1,
        query_time_ms=3,
    )
    handler, _ = _handler(response)

    result = await handler.execute(
        "search",
        {"query": "revenue"},
        ToolContext(chat_id="c1", user_id="u1", user_email="u1@example.com"),
    )

    [search_result] = [
        block for block in result.content if block["type"] == "search_result"
    ]
    assert search_result["content_type"] == "email_thread"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("document_id", "include_passages"), [(None, True), ("_ref:d1", False)]
)
async def test_passages_are_requested_unless_searching_inside_a_document(
    document_id: str | None, include_passages: bool
):
    handler, searcher = _handler(_empty_response())

    await handler.execute(
        "search",
        {"query": "roadmap", "document_id": document_id},
        ToolContext(chat_id="c1", user_id="u1", user_email="u1@example.com"),
    )

    assert _sent_request(searcher).include_passages is include_passages
