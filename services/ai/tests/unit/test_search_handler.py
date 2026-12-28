"""SearchToolHandler: identity forwarded to the searcher and failure reporting."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from tools.registry import ToolContext
from tools.search_handler import (
    _RESULT_TEXT_BUDGET,
    _SHORT_EXCERPT_CHARS,
    SearchToolHandler,
)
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


def _result(
    doc_id: str,
    highlights: list[str],
    *,
    url: str | None = None,
    attributes: dict | None = None,
    metadata: dict | None = None,
) -> SearchResult:
    return SearchResult(
        document=Document(
            id=doc_id,
            title=f"Document {doc_id}",
            content_type="document",
            url=url,
            attributes=attributes,
            metadata=metadata,
        ),
        highlights=highlights,
        source_type="google_drive",
    )


async def _search(
    results: list[SearchResult], tool_input: dict | None = None
) -> list[list[str]]:
    """Run a search and return the text blocks of each result."""
    handler, _ = _handler(
        SearchResponse(results=results, total_count=len(results), query_time_ms=1)
    )
    tool_result = await handler.execute(
        "search",
        tool_input or {"query": "roadmap"},
        ToolContext(chat_id="c1", user_id="u1", user_email="u1@example.com"),
    )
    assert not tool_result.is_error
    return [[block["text"] for block in r["content"]] for r in tool_result.content]


def _document_texts(blocks: list[str]) -> list[str]:
    return [text for text in blocks if not text.startswith("[")]


@pytest.mark.asyncio
async def test_best_ranked_results_keep_their_passages_within_the_budget():
    passages = [str(i) * 2000 for i in range(5)]

    results = await _search([_result(f"d{i}", [p]) for i, p in enumerate(passages)])

    texts = [_document_texts(blocks) for blocks in results]
    assert texts[:3] == [[p] for p in passages[:3]]
    # The rest stay listed with an excerpt, so the model can open them.
    for i in (3, 4):
        assert texts[i] == [str(i) * _SHORT_EXCERPT_CHARS + "…"]
    full = sum(len(text) for [text] in texts[:3])
    assert full <= _RESULT_TEXT_BUDGET


@pytest.mark.asyncio
async def test_keyword_excerpt_stays_when_the_passage_exceeds_the_budget():
    results = await _search(
        [
            _result("d1", ["a" * (_RESULT_TEXT_BUDGET - 100)]),
            _result("d2", ["the **roadmap**", "b" * 1000]),
        ]
    )

    assert _document_texts(results[1]) == ["the **roadmap**"]


@pytest.mark.asyncio
async def test_text_of_an_earlier_result_is_not_repeated():
    results = await _search(
        [
            _result("d1", ["Offsite moved to May."]),
            _result("d2", ["Offsite  moved\nto May.", "Catering is booked."]),
        ]
    )

    assert _document_texts(results[0]) == ["Offsite moved to May."]
    assert _document_texts(results[1]) == ["Catering is booked."]


@pytest.mark.asyncio
async def test_result_with_only_repeated_text_keeps_an_excerpt():
    """An email and the file attached to it can share a passage. The second one
    must not reach the model without any text."""
    passage = "The invoice is due in May. " * 20

    results = await _search([_result("mail", [passage]), _result("file", [passage])])

    assert _document_texts(results[0]) == [passage]
    [excerpt] = _document_texts(results[1])
    assert excerpt.endswith("…")
    assert len(excerpt) <= _SHORT_EXCERPT_CHARS + 1


@pytest.mark.asyncio
async def test_search_inside_a_document_is_not_shortened():
    chunks = [str(i) * 3000 for i in range(4)]

    [blocks] = await _search(
        [_result("d1", chunks)], {"query": "roadmap", "document_id": "_ref:d1"}
    )

    assert _document_texts(blocks) == chunks


@pytest.mark.asyncio
async def test_metadata_is_sent_once():
    [blocks] = await _search(
        [
            _result(
                "d1",
                ["the roadmap"],
                url="https://example.com/d1",
                attributes={"from": "ann@example.com", "folder": "Inbox"},
                metadata={
                    "extra": {
                        "from": "ann@example.com",
                        "folder": "Archive",
                        "message_count": 2,
                    }
                },
            )
        ]
    )

    assert "[Attributes: from: ann@example.com, folder: Inbox]" in blocks
    # A value that differs from the attribute is information, not a repetition.
    assert "[Extra: folder: Archive, message_count: 2]" in blocks
    assert [text for text in blocks if "https://example.com/d1" in text] == [
        "[URL: https://example.com/d1]"
    ]


@pytest.mark.asyncio
async def test_extra_block_is_dropped_when_it_only_repeats_attributes():
    [blocks] = await _search(
        [
            _result(
                "d1",
                ["the roadmap"],
                attributes={"folder": "Inbox"},
                metadata={"extra": {"folder": "Inbox"}},
            )
        ]
    )

    assert not [text for text in blocks if text.startswith("[Extra")]
