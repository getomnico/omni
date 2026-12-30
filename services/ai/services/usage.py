"""Token usage tracking for LLM and embedding calls."""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from enum import StrEnum

from anthropic.types.message_stream_event import MessageStreamEvent

from db.usage_events import UsageEvent, UsageEventKind, UsageEventsRepository
from extensions import usage_team_id
from utils.async_iterators import ClosableAsyncIterator, close_async_iterator

logger = logging.getLogger(__name__)


class UsagePurpose(StrEnum):
    CHAT = "chat"
    TITLE_GENERATION = "title_generation"
    COMPACTION = "compaction"
    SEARCH_SUMMARY = "search_summary"
    SUGGESTED_QUESTIONS = "suggested_questions"
    EMBEDDING_INDEX = "embedding_index"
    EMBEDDING_QUERY = "embedding_query"
    SUBAGENT = "subagent"
    MODEL_ROUTING = "model_routing"
    MEMORY_REVIEW = "memory_review"
    APPROVAL_CHECK = "approval_check"


@dataclass
class UsageContext:
    """Metadata for a usage record — everything except the token counts."""

    user_id: str | None
    model_id: str | None  # None for embedding models, which have no models row
    model_name: str
    provider_type: str
    purpose: UsagePurpose
    chat_id: str | None = None
    # Always None since agents became scheduled tasks. Kept while extensions still read it.
    agent_id: str | None = None
    agent_run_id: str | None = None


@dataclass
class TokenCounts:
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0


async def _persist_usage(
    events_repo: UsageEventsRepository,
    ctx: UsageContext,
    tokens: TokenCounts,
    latency_ms: int | None,
    kind: UsageEventKind = UsageEventKind.LLM,
    request_count: int = 1,
) -> None:
    try:
        await events_repo.insert(
            UsageEvent(
                kind=kind,
                purpose=ctx.purpose,
                provider_type=ctx.provider_type,
                user_id=ctx.user_id,
                chat_id=ctx.chat_id,
                agent_id=ctx.agent_id,
                agent_run_id=ctx.agent_run_id,
                team_id=await usage_team_id(ctx),
                model_id=ctx.model_id,
                model_name=ctx.model_name,
                input_tokens=tokens.input_tokens,
                output_tokens=tokens.output_tokens,
                cache_read_tokens=tokens.cache_read_tokens,
                cache_creation_tokens=tokens.cache_creation_tokens,
                request_count=request_count,
                latency_ms=latency_ms,
            )
        )
    except Exception:
        logger.warning("Failed to persist usage event", exc_info=True)


class UsageTracker:
    """Wraps an LLM event stream, captures token usage, and persists it fire-and-forget."""

    def __init__(
        self,
        ctx: UsageContext,
        events_repo: UsageEventsRepository | None = None,
    ):
        self._events_repo = events_repo or UsageEventsRepository()
        self._ctx = ctx
        self._started_at: float | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self.cache_creation_tokens = 0

    async def wrap_stream(
        self, stream: ClosableAsyncIterator[MessageStreamEvent]
    ) -> AsyncGenerator[MessageStreamEvent, None]:
        self._started_at = time.monotonic()
        async with close_async_iterator(stream) as input_stream:
            async for event in input_stream:
                if event.type == "message_start":
                    usage = event.message.usage
                    self.input_tokens = usage.input_tokens
                    self.output_tokens = usage.output_tokens
                    self.cache_read_tokens = (
                        getattr(usage, "cache_read_input_tokens", 0) or 0
                    )
                    self.cache_creation_tokens = (
                        getattr(usage, "cache_creation_input_tokens", 0) or 0
                    )
                elif event.type == "message_delta":
                    usage = getattr(event, "usage", None)
                    if usage:
                        # Providers that only learn input_tokens at stream end emit them
                        # on the final message_delta. Overwrite when present; last delta wins.
                        input_tokens = getattr(usage, "input_tokens", None)
                        if input_tokens is not None:
                            self.input_tokens = input_tokens
                        self.output_tokens = usage.output_tokens
                        cache_read = getattr(usage, "cache_read_input_tokens", None)
                        if cache_read is not None:
                            self.cache_read_tokens = cache_read
                        cache_creation = getattr(
                            usage, "cache_creation_input_tokens", None
                        )
                        if cache_creation is not None:
                            self.cache_creation_tokens = cache_creation
                yield event

    def save(self) -> None:
        """Fire-and-forget: persist usage record without blocking the caller."""
        if not (self.input_tokens or self.output_tokens):
            return

        logger.info(
            "LLM usage: purpose=%s model=%s input_tokens=%s output_tokens=%s",
            self._ctx.purpose,
            self._ctx.model_name,
            self.input_tokens,
            self.output_tokens,
        )
        # Callers save as soon as the stream ends, so this is the end-of-stream time.
        latency_ms = (
            round((time.monotonic() - self._started_at) * 1000)
            if self._started_at is not None
            else None
        )
        asyncio.create_task(self._persist(latency_ms))

    async def _persist(self, latency_ms: int | None) -> None:
        await _persist_usage(
            self._events_repo,
            self._ctx,
            TokenCounts(
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                cache_read_tokens=self.cache_read_tokens,
                cache_creation_tokens=self.cache_creation_tokens,
            ),
            latency_ms,
        )


def track_usage(
    ctx: UsageContext,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    latency_ms: int | None = None,
    events_repo: UsageEventsRepository | None = None,
) -> None:
    """One-shot helper for non-streaming calls where we already have the token counts."""
    if not (input_tokens or output_tokens):
        return

    logger.info(
        "LLM usage: purpose=%s model=%s input_tokens=%s output_tokens=%s",
        ctx.purpose,
        ctx.model_name,
        input_tokens,
        output_tokens,
    )
    asyncio.create_task(
        _persist_usage(
            events_repo or UsageEventsRepository(),
            ctx,
            TokenCounts(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
            ),
            latency_ms,
        )
    )


def track_embedding_usage(
    ctx: UsageContext,
    input_tokens: int | None,
    request_count: int,
    latency_ms: int | None = None,
    events_repo: UsageEventsRepository | None = None,
) -> None:
    """Persist an embedding call without blocking the caller. Providers that
    report no token count are recorded by their request count alone."""
    logger.debug(
        "Embedding usage: purpose=%s model=%s input_tokens=%s requests=%s",
        ctx.purpose,
        ctx.model_name,
        input_tokens,
        request_count,
    )
    asyncio.create_task(
        _persist_usage(
            events_repo or UsageEventsRepository(),
            ctx,
            TokenCounts(input_tokens=input_tokens or 0, output_tokens=0),
            latency_ms,
            kind=UsageEventKind.EMBEDDING,
            request_count=request_count,
        )
    )
