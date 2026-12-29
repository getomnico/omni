"""SearchToolHandler: wraps existing search functionality."""

from __future__ import annotations

import json
import logging
import time
import redis.asyncio as aioredis
from pydantic import ValidationError
from anthropic.types import (
    TextBlockParam,
    CitationsConfigParam,
    ToolParam,
)

from datetime_utils import document_content_date, format_search_date
from db.models import UserConfiguration
from models.chat import SearchToolParams
from providers.anthropic_message_adapter import OmniSearchResultBlockParam
from tools.searcher_tool import SearcherTool
from tools.searcher_client import (
    SearcherClient,
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from tools.connector_handler import SearchOperator
from tools.registry import ToolContext, ToolResult

logger = logging.getLogger(__name__)

_TOOL_NAMES = {"search"}

# Operators already documented as universal — exclude from connector-specific lists
_UNIVERSAL_OPERATORS = {"by", "in", "from", "type", "before", "after"}

TYPE_VALID_VALUES = [
    "sheet",
    "doc",
    "slide",
    "pdf",
    "issue",
    "pr",
    "page",
    "email",
    "meeting",
]

_MAX_DISPLAYED_VALUES = 20
_OPERATOR_VALUES_CACHE_KEY = "search:operator_values"
_OPERATOR_VALUES_CACHE_TTL = 300  # 5 minutes

# Text from the results that one search may add to the conversation. Every later
# model call reads it again, so it is bounded however long the passages are. It
# fits about seven passages: with less, the best vector match often lost its
# passage, because results found by both keywords and vectors rank above it.
_RESULT_TEXT_BUDGET = 10_000
# Below the budget a result keeps this much, enough to judge whether to open it.
_SHORT_EXCERPT_CHARS = 200


# In-memory cache so the hot path (every LLM call) is a timestamp check, not a Redis round-trip.
_operator_values_mem: dict[str, list[str]] = {}
_operator_values_mem_ts: float = 0


async def fetch_operator_values(
    searcher_client: SearcherClient,
    search_operators: list[SearchOperator],
    redis_client: aioredis.Redis | None = None,
) -> dict[str, list[str]]:
    """Fetch and cache distinct values for dynamic search operators.

    Cache hierarchy: in-memory (instant) → Redis (network) → searcher API (DB query).
    """
    global _operator_values_mem, _operator_values_mem_ts

    now = time.monotonic()
    if (
        _operator_values_mem
        and (now - _operator_values_mem_ts) < _OPERATOR_VALUES_CACHE_TTL
    ):
        return _operator_values_mem

    if redis_client:
        try:
            cached = await redis_client.get(_OPERATOR_VALUES_CACHE_KEY)
            if cached:
                _operator_values_mem = json.loads(cached)
                _operator_values_mem_ts = now
                return _operator_values_mem
        except Exception as e:
            logger.warning(f"Failed to read operator values cache: {e}")

    attribute_keys = [
        op.attribute_key
        for op in search_operators
        if op.operator not in _UNIVERSAL_OPERATORS and op.attribute_key
    ]
    if not attribute_keys:
        return {}

    try:
        values = await searcher_client.get_attribute_values(attribute_keys)
    except Exception as e:
        logger.warning(f"Failed to fetch operator values from searcher: {e}")
        return {}

    _operator_values_mem = values
    _operator_values_mem_ts = now

    if redis_client and values:
        try:
            await redis_client.set(
                _OPERATOR_VALUES_CACHE_KEY,
                json.dumps(values),
                ex=_OPERATOR_VALUES_CACHE_TTL,
            )
        except Exception as e:
            logger.warning(f"Failed to cache operator values: {e}")

    return values


def _shorten(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "…"


def _select_result_texts(results: list[SearchResult]) -> list[list[str]]:
    """Choose the text each result contributes, best-ranked results first.

    Highlights are added in full until the budget is used up. One that an earlier
    result already contributed is left out, because the same text is often indexed
    more than once, for example as an email attachment and as a file. A result
    that would end up without text keeps a short excerpt, so the model can still
    tell what it is.
    """
    remaining = _RESULT_TEXT_BUDGET
    seen: set[str] = set()
    selected: list[list[str]] = []
    for result in results:
        texts: list[str] = []
        for highlight in result.highlights:
            key = " ".join(highlight.split())
            if key in seen or len(highlight) > remaining:
                continue
            seen.add(key)
            texts.append(highlight)
            remaining -= len(highlight)
        if not texts and result.highlights:
            texts.append(_shorten(result.highlights[0], _SHORT_EXCERPT_CHARS))
        selected.append(texts)
    return selected


def _build_query_description(
    search_operators: list[SearchOperator],
    connected_source_types: list[str] | None = None,
    operator_values: dict[str, list[str]] | None = None,
) -> str:
    """Build a rich description for the query parameter with operator syntax."""
    # Build in: values from connected source types (the searcher accepts source_type values directly)
    if connected_source_types:
        in_values_str = f". Values: {', '.join(sorted(connected_source_types))}"
    else:
        in_values_str = ""

    type_values_str = ", ".join(TYPE_VALID_VALUES)

    lines = [
        "The search query. Supports inline operators for filtering:",
        "",
        "Universal operators:",
        f"- in:<source> — filter by app{in_values_str}",
        "- by:<person> — filter by author/creator",
        "- from:<person> — filter by sender (emails, messages)",
        f"- type:<type> — content type. Values: {type_values_str}",
        "- before:<date> / after:<date> — date range (YYYY-MM-DD, YYYY-MM, or YYYY)",
        "Date keywords (no operator needed): last week, last month, this week, yesterday, today",
    ]

    # Group connector-specific operators by source_type
    ops_by_source: dict[str, list[str]] = {}
    for op in search_operators:
        if op.operator in _UNIVERSAL_OPERATORS:
            continue
        display_name = op.display_name or op.source_type

        # Build operator text with values if available
        values = (operator_values or {}).get(op.attribute_key, [])
        if values:
            displayed = values[:_MAX_DISPLAYED_VALUES]
            suffix = ", ..." if len(values) > _MAX_DISPLAYED_VALUES else ""
            values_str = f" ({', '.join(displayed)}{suffix})"
        else:
            values_str = ""
        ops_by_source.setdefault(display_name, []).append(
            f"{op.operator}:<value>{values_str}"
        )

    if ops_by_source:
        lines.append("")
        lines.append("Connector-specific operators:")
        for source_name in sorted(ops_by_source):
            ops_str = ", ".join(sorted(ops_by_source[source_name]))
            lines.append(f"- {source_name}: {ops_str}")

    lines.append("")
    lines.append(
        'Examples: "status:done in:jira sprint tasks", "type:pdf after:2024-01 invoice", "budget last week"'
    )
    lines.append("")
    lines.append(
        "Important: Boolean operators (AND, OR, NOT) are NOT supported. "
        "Use multiple inline operators in the same query instead."
    )

    return "\n".join(lines)


def _build_search_tools(
    search_operators: list[SearchOperator] | None = None,
    connected_source_types: list[str] | None = None,
    operator_values: dict[str, list[str]] | None = None,
) -> list[dict]:
    """Build the search tool definition with dynamic operators."""
    query_desc = _build_query_description(
        search_operators or [],
        connected_source_types=connected_source_types,
        operator_values=operator_values,
    )

    return [
        {
            "name": "search",
            "description": "Search the Omni unified index across all connected apps using hybrid text and semantic search — documents, emails, messages, pages, and any other content your connectors sync. This is the primary tool for finding workplace information to answer user questions. Use inline query operators (in:, by:, type:, status:, etc.) for filtering. For people-directory lookups (a person's title, manager, email or office), use search_people instead, after loading the people toolset.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": query_desc,
                    },
                    "document_id": {
                        "type": "string",
                        "description": "Optional: restrict search to a specific document by its doc_ref ID. Use this to search within a single document for relevant sections.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of results to return (default: 10)",
                    },
                },
                "required": ["query"],
            },
        },
    ]


class SearchToolHandler:
    """Wraps existing search logic as a ToolHandler."""

    def __init__(
        self,
        searcher_tool: SearcherTool,
        search_operators: list[SearchOperator] | None = None,
        connected_source_types: list[str] | None = None,
        operator_values: dict[str, list[str]] | None = None,
    ) -> None:
        self._searcher = searcher_tool
        self._tools = _build_search_tools(
            search_operators,
            connected_source_types=connected_source_types,
            operator_values=operator_values,
        )

    def get_tools(self) -> list[ToolParam]:
        return self._tools

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in _TOOL_NAMES

    def requires_approval(self, tool_name: str) -> bool:
        return False  # search is read-only

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        if tool_name == "search":
            return await self._execute_search(tool_input, context)
        return ToolResult(
            content=[{"type": "text", "text": f"Unknown search tool: {tool_name}"}],
            is_error=True,
        )

    async def _execute_search(
        self, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        try:
            params = SearchToolParams.model_validate(tool_input)
        except ValidationError as e:
            logger.error(f"Invalid search input: {e}")
            return ToolResult(
                content=[{"type": "text", "text": f"Invalid parameters: {e}"}],
                is_error=True,
            )

        # Strip the _ref: prefix if the LLM passes the internal reference token as document_id
        if params.document_id and params.document_id.startswith("_ref:"):
            params.document_id = params.document_id[len("_ref:") :]

        logger.info(
            f"Executing search with query: {params.query}, document_id: {params.document_id}, context: {context}"
        )
        search_user_id = None if context.skip_permission_check else context.user_id
        search_user_email = (
            None if context.skip_permission_check else context.user_email
        )
        try:
            search_results = await _execute_search_tool(
                self._searcher,
                params,
                search_user_id,
                search_user_email,
                context.original_user_query,
                context.user_configuration,
                admin_access=context.skip_permission_check,
            )
        except Exception as e:
            logger.error(f"Search failed: {e}")
            return ToolResult(
                content=[{"type": "text", "text": f"Search failed: {e}"}],
                is_error=True,
            )

        # A search inside one document is a request for its text, so the budget
        # only applies to searches across documents.
        result_texts = (
            [result.highlights for result in search_results]
            if params.document_id
            else _select_result_texts(search_results)
        )

        content_blocks: list = []
        for result, texts in zip(search_results, result_texts, strict=True):
            doc = result.document
            source_type = result.source_type or doc.source_type
            doc_content_text_blocks = [
                TextBlockParam(type="text", text=text) for text in texts
            ]

            # Connectors may emit a human-readable "doc_source" attribute as a
            # fallback when no webmail/web URL exists (e.g. IMAP emails).
            # Format (IMAP): "imap:{account} / {folder} / {YYYY-MM-DD} / {subject}"
            attr_doc_source: str | None = (doc.attributes or {}).get("doc_source")

            content_date = document_content_date(doc.metadata, doc.attributes)
            date_str = (
                format_search_date(content_date, context.user_configuration)
                if content_date
                else None
            )

            # A human-readable location lets every LLM provider cite the document
            # without connector-specific logic here. Documents with a URL are cited
            # by the [URL: ...] block below, so it is not repeated here.
            if attr_doc_source:
                doc_id_block = TextBlockParam(
                    type="text", text=f"[Document source: {attr_doc_source}]"
                )
            else:
                doc_id_block = None

            # Always emit a [_ref:ULID] block so the LLM can pass it to read_document.
            # This is an internal tool reference, not for display to the user, and
            # the only place where the LLM finds the ULID.
            ref_block = TextBlockParam(type="text", text=f"[_ref:{doc.id}]")

            metadata_blocks = [
                *([] if doc_id_block is None else [doc_id_block]),
                ref_block,
                TextBlockParam(type="text", text=f"[Document Name: {doc.title}]"),
                TextBlockParam(
                    type="text",
                    text=f"[Source: {source_type or 'unknown'}]",
                ),
            ]
            if doc.url:
                metadata_blocks.append(
                    TextBlockParam(type="text", text=f"[URL: {doc.url}]")
                )

            if date_str:
                metadata_blocks.append(
                    TextBlockParam(type="text", text=f"[Date: {date_str}]")
                )

            if doc.attributes:
                attrs_str = ", ".join(f"{k}: {v}" for k, v in doc.attributes.items())
                metadata_blocks.append(
                    TextBlockParam(type="text", text=f"[Attributes: {attrs_str}]")
                )

            extra = (doc.metadata or {}).get("extra")
            if extra and isinstance(extra, dict):
                # Connectors store some fields in both places.
                attributes = doc.attributes or {}
                extra_str = ", ".join(
                    f"{k}: {v}"
                    for k, v in extra.items()
                    if k not in attributes or attributes[k] != v
                )
                if extra_str:
                    metadata_blocks.append(
                        TextBlockParam(type="text", text=f"[Extra: {extra_str}]")
                    )

            # Use doc_source attribute as the citation source when no URL is available.
            # This is the value shown in Anthropic 【source】 citation markers and
            # serialised as [title](source) for OpenAI.
            doc_source = doc.url or attr_doc_source or "<unknown>"

            search_result = OmniSearchResultBlockParam(
                type="search_result",
                title=doc.title,
                source=doc_source,
                source_type=source_type,
                document_id=doc.id,
                content=[*metadata_blocks, *doc_content_text_blocks],
                citations=CitationsConfigParam(enabled=True),
            )
            if content_date:
                search_result["date"] = content_date.isoformat()
            if doc.content_type:
                search_result["content_type"] = doc.content_type
            content_blocks.append(search_result)

        return ToolResult(content=content_blocks)


async def _execute_search_tool(
    searcher_tool: SearcherTool,
    tool_input: SearchToolParams,
    user_id: str | None,
    user_email: str | None = None,
    original_user_query: str | None = None,
    user_configuration: UserConfiguration | None = None,
    admin_access: bool = False,
) -> list[SearchResult]:
    """Execute search tool by calling omni-searcher."""
    search_request = SearchRequest(
        query=tool_input.query,
        document_id=tool_input.document_id,
        limit=tool_input.limit or 10,
        offset=0,
        mode="hybrid",
        user_id=user_id,
        user_email=user_email,
        admin_access=admin_access,
        is_generated_query=True,
        original_user_query=original_user_query,
        user_configuration=user_configuration,
        include_facets=False,
        ignore_typos=True,
    )
    response: SearchResponse = await searcher_tool.handle(search_request)
    return response.results
