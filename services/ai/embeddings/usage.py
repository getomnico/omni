"""Records the paid API requests behind one embedding call in the usage ledger."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from services.usage import UsageContext, UsagePurpose, track_embedding_usage

logger = logging.getLogger(__name__)


@dataclass
class EmbeddingUsage:
    """Running total over the API requests made for one embedding call."""

    request_count: int = 0
    input_tokens: int | None = None  # None when the provider reports no counts

    def add_request(self, input_tokens: int | None) -> None:
        self.request_count += 1
        if input_tokens is not None:
            self.input_tokens = (self.input_tokens or 0) + input_tokens


class _TokenUsage(BaseModel):
    prompt_tokens: int | None = None
    total_tokens: int | None = None


class _ResponseWithUsage(BaseModel):
    usage: _TokenUsage | None = None


def input_tokens_from_response(response: dict) -> int | None:
    """Read the token count from an OpenAI-style embeddings response."""
    try:
        usage = _ResponseWithUsage.model_validate(response).usage
    except ValidationError:
        # The embeddings are still good, so don't fail the call over the count.
        logger.warning("Unrecognized usage in embedding response", exc_info=True)
        return None
    if usage is None:
        return None
    return (
        usage.prompt_tokens if usage.prompt_tokens is not None else usage.total_tokens
    )


@contextmanager
def record_embedding_usage(
    provider_type: str, model_name: str, task: str
) -> Iterator[EmbeddingUsage]:
    """Write one ledger row for the requests added to the yielded total.

    Requests that succeeded are recorded even if a later one fails. The write
    runs in the background, so indexing never waits for it.
    """
    usage = EmbeddingUsage()
    started_at = time.monotonic()
    try:
        yield usage
    finally:
        if usage.request_count:
            track_embedding_usage(
                UsageContext(
                    user_id=None,
                    model_id=None,
                    model_name=model_name,
                    provider_type=provider_type,
                    purpose=(
                        UsagePurpose.EMBEDDING_QUERY
                        if task == "query"
                        else UsagePurpose.EMBEDDING_INDEX
                    ),
                ),
                input_tokens=usage.input_tokens,
                request_count=usage.request_count,
                latency_ms=round((time.monotonic() - started_at) * 1000),
            )
