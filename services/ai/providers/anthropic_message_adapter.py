"""Adapters for Omni's Anthropic-shaped internal messages.

Omni stores a small number of internal-only fields on Anthropic-compatible blocks
so the UI and downstream logic can retain source metadata. Anthropic-family APIs
reject those extras, so providers must pass messages through this adapter before
sending requests.
"""

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import cast

from anthropic.types import (
    ContentBlockParam,
    DocumentBlockParam,
    MessageParam,
    SearchResultBlockParam,
    TextBlockParam,
    TextCitationParam,
    ToolResultBlockParam,
)
from anthropic.types.tool_result_block_param import (
    Content as ToolResultContentBlockParam,
)

logger = logging.getLogger(__name__)


class OmniSearchResultBlockParam(SearchResultBlockParam, total=False):
    source_type: str
    # Lets the chat UI resolve a citation back to the indexed document, even after
    # the stream redacts the result content that carries the [_ref:ULID] marker.
    document_id: str
    # ISO-8601 time the document's content last changed, shown next to the source.
    date: str
    # The indexed document's content type (e.g. "email_thread"), so the chat UI
    # renders a source by what it is, not by the connector it came from.
    content_type: str


class OmniDocumentBlockParam(DocumentBlockParam, total=False):
    """A document read from the index, with the fields the chat UI needs to link
    citations of it back to the original."""

    document_id: str
    url: str
    source_type: str
    date: str
    content_type: str


_OMNI_DOCUMENT_FIELDS = ("document_id", "url", "source_type", "date", "content_type")

type OmniContentBlockParam = (
    ContentBlockParam | OmniSearchResultBlockParam | OmniDocumentBlockParam
)
type OmniToolResultContentBlockParam = (
    ToolResultContentBlockParam | OmniSearchResultBlockParam | OmniDocumentBlockParam
)
type AnthropicMessageContent = str | Iterable[OmniContentBlockParam]


def _is_empty_text_block(block: ContentBlockParam) -> bool:
    """Return True if *block* is a text content block with empty/whitespace-only text."""
    return bool(block.get("type") == "text" and not (block.get("text") or "").strip())


def _drain_empty_text_blocks(blocks: list[ContentBlockParam]) -> bool:
    """Remove empty text blocks in-place; return True if any were removed."""
    before = len(blocks)
    blocks[:] = [b for b in blocks if not _is_empty_text_block(b)]
    return len(blocks) < before


def extract_text_document(block: DocumentBlockParam) -> str | None:
    """Convert a text-backed document block into provider-neutral text."""
    if block.get("type") != "document":
        return None

    source = block.get("source")
    if not isinstance(source, dict) or source.get("type") != "text":
        return None

    data = source.get("data")
    if not isinstance(data, str) or not data:
        return None

    title = block.get("title")
    if isinstance(title, str) and title:
        return f"Document title: {json.dumps(title, ensure_ascii=False)}\nDocument content:\n{data}"
    return f"Document content:\n{data}"


def build_messages_for_anthropic_api(
    messages: list[MessageParam],
) -> list[MessageParam]:
    """Convert Omni's internal message blocks to Anthropic's request shape."""
    built: list[MessageParam] = [
        {
            "role": msg["role"],
            "content": _build_content_for_api(
                cast(AnthropicMessageContent, msg["content"])
            ),
        }
        for msg in messages
    ]
    return _drop_unresolvable_citations(built)


@dataclass(frozen=True)
class _CitableDocument:
    title: str | None
    text_length: int | None
    content_block_count: int | None


@dataclass(frozen=True)
class _CitableSearchResult:
    title: str
    source: str
    content_block_count: int | None


@dataclass
class _CitableBlocks:
    """The document and search result blocks of a request, in the order Anthropic
    numbers them for citations."""

    documents: list[_CitableDocument] = field(default_factory=list)
    search_results: list[_CitableSearchResult] = field(default_factory=list)

    def add(self, block: ContentBlockParam | ToolResultContentBlockParam) -> None:
        if block["type"] == "document":
            source = block["source"]
            data = source.get("data") if source["type"] == "text" else None
            content = source.get("content") if source["type"] == "content" else None
            self.documents.append(
                _CitableDocument(
                    title=block.get("title"),
                    text_length=len(data) if isinstance(data, str) else None,
                    content_block_count=(
                        len(content) if isinstance(content, list) else None
                    ),
                )
            )
        elif block["type"] == "search_result":
            result_content = block["content"]
            self.search_results.append(
                _CitableSearchResult(
                    title=block["title"],
                    source=block["source"],
                    content_block_count=(
                        len(result_content)
                        if isinstance(result_content, list)
                        else None
                    ),
                )
            )


def _collect_citable_blocks(messages: list[MessageParam]) -> _CitableBlocks:
    citable = _CitableBlocks()
    for msg in messages:
        content = msg["content"]
        if isinstance(content, str):
            continue
        for block in cast(list[ContentBlockParam], content):
            citable.add(block)
            if block["type"] == "tool_result":
                nested = block.get("content")
                if isinstance(nested, list):
                    for nested_block in nested:
                        citable.add(nested_block)
    return citable


def _range_fits(start: int, end: int, length: int | None) -> bool:
    return length is not None and 0 <= start <= end <= length


def _citation_resolves(citation: TextCitationParam, citable: _CitableBlocks) -> bool:
    """Whether *citation* still points at the block it was made from.

    The title alone is not enough: the same document can be read several times
    (e.g. different line ranges), so the cited range must also fit the block.
    """
    if citation["type"] in ("char_location", "page_location", "content_block_location"):
        index = citation["document_index"]
        if not 0 <= index < len(citable.documents):
            return False
        document = citable.documents[index]
        if document.title != citation.get("document_title"):
            return False
        if citation["type"] == "char_location":
            return _range_fits(
                citation["start_char_index"],
                citation["end_char_index"],
                document.text_length,
            )
        if citation["type"] == "content_block_location":
            return _range_fits(
                citation["start_block_index"],
                citation["end_block_index"],
                document.content_block_count,
            )
        return True
    if citation["type"] == "search_result_location":
        index = citation["search_result_index"]
        if not 0 <= index < len(citable.search_results):
            return False
        search_result = citable.search_results[index]
        return (
            search_result.title == citation["title"]
            and search_result.source == citation["source"]
            and _range_fits(
                citation["start_block_index"],
                citation["end_block_index"],
                search_result.content_block_count,
            )
        )
    return True


def _drop_unresolvable_citations(messages: list[MessageParam]) -> list[MessageParam]:
    """Remove history citations whose cited block is no longer in the request.

    Anthropic numbers documents and search results across the whole request, so
    once compaction summarizes the messages holding the cited blocks, the stored
    indices point past the end or at a different block and the API rejects the
    request. The stored messages keep their citations for the chat UI.
    """
    citable = _collect_citable_blocks(messages)
    dropped = 0
    result: list[MessageParam] = []
    for msg in messages:
        content = msg["content"]
        if isinstance(content, str):
            result.append(msg)
            continue
        blocks: list[ContentBlockParam] = []
        for block in cast(list[ContentBlockParam], content):
            if block["type"] == "text":
                block, removed = _without_unresolvable_citations(
                    cast(TextBlockParam, block), citable
                )
                dropped += removed
            blocks.append(block)
        result.append({"role": msg["role"], "content": blocks})
    if dropped:
        logger.info(
            "Dropped %d history citation(s) whose cited block is no longer in the request",
            dropped,
        )
    return result


def _without_unresolvable_citations(
    block: TextBlockParam, citable: _CitableBlocks
) -> tuple[TextBlockParam, int]:
    citations = list(block.get("citations") or [])
    kept = [c for c in citations if _citation_resolves(c, citable)]
    if len(kept) == len(citations):
        return block, 0
    stripped = cast(
        TextBlockParam,
        {key: value for key, value in block.items() if key != "citations"},
    )
    if kept:
        stripped["citations"] = kept
    return stripped, len(citations) - len(kept)


def _build_content_for_api(
    content: AnthropicMessageContent,
) -> str | list[ContentBlockParam]:
    if isinstance(content, str):
        return content
    blocks = [_build_block_for_api(block) for block in content]
    _drain_empty_text_blocks(blocks)
    return blocks


def _build_block_for_api(block: OmniContentBlockParam) -> ContentBlockParam:
    if block["type"] == "tool_result":
        return _build_tool_result_block_for_api(cast(ToolResultBlockParam, block))
    if block["type"] == "search_result":
        return _build_search_result_block_for_api(
            cast(OmniSearchResultBlockParam, block)
        )
    if block["type"] == "document":
        return _build_document_block_for_api(cast(OmniDocumentBlockParam, block))
    return block


def _build_tool_result_block_for_api(
    block: ToolResultBlockParam,
) -> ToolResultBlockParam:
    result = ToolResultBlockParam(
        type="tool_result",
        tool_use_id=block["tool_use_id"],
    )
    if "content" in block:
        result["content"] = _build_tool_result_content_for_api(block["content"])
    if "is_error" in block:
        result["is_error"] = block["is_error"]
    if "cache_control" in block:
        result["cache_control"] = block["cache_control"]
    return result


def _build_tool_result_content_for_api(
    content: str | Iterable[OmniToolResultContentBlockParam],
) -> str | list[ToolResultContentBlockParam]:
    if isinstance(content, str):
        return content
    blocks = [_build_tool_result_content_block_for_api(block) for block in content]
    _drain_empty_text_blocks(blocks)
    return blocks


def _build_tool_result_content_block_for_api(
    block: OmniToolResultContentBlockParam,
) -> ToolResultContentBlockParam:
    if block["type"] == "search_result":
        return _build_search_result_block_for_api(
            cast(OmniSearchResultBlockParam, block)
        )
    if block["type"] == "document":
        return _build_document_block_for_api(cast(OmniDocumentBlockParam, block))
    return block


def _build_document_block_for_api(block: OmniDocumentBlockParam) -> DocumentBlockParam:
    return cast(
        DocumentBlockParam,
        {
            key: value
            for key, value in block.items()
            if key not in _OMNI_DOCUMENT_FIELDS
        },
    )


def _build_search_result_block_for_api(
    block: OmniSearchResultBlockParam,
) -> SearchResultBlockParam:
    result = SearchResultBlockParam(
        type="search_result",
        title=block["title"],
        source=block["source"],
        content=block["content"],
    )
    if "citations" in block:
        result["citations"] = block["citations"]
    if "cache_control" in block:
        result["cache_control"] = block["cache_control"]
    return result
