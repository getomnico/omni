"""The old, mem0-shaped memory interface. Nothing calls it any more; it stays
only until mem0 is removed. The interface in use is `memory.interface`.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from anthropic.types import MessageParam

# ---------------------------------------------------------------------------
# Namespace keys
# ---------------------------------------------------------------------------


def user_key(user_id: str) -> str:
    """Namespace for chat memory belonging to a user."""
    return f"user:{user_id}"


def agent_key(agent_id: str) -> str:
    """Namespace for memory belonging to a background agent.

    Both org agents and personal agents use this — the agent id is
    unique across the agents table, so there's no need to encode the
    agent type or owner in the key.
    """
    return f"agent:{agent_id}"


# ---------------------------------------------------------------------------
# Provider interface
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MemoryRecord:
    """A persisted memory — what the provider actually stores.

    `text` is the LLM-consumable surface every consumer ultimately injects
    into a system prompt. `metadata` is an opaque bag for provider-specific
    extras (mem0's embedder fingerprint, a future native provider's source
    message id, etc.) — accessible if needed but never required.
    """

    id: str
    text: str
    key: str
    created_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MemorySearchHit:
    """A search result: the record plus the relevance score that surfaced it."""

    record: MemoryRecord
    score: float


# Default page size for `MemoryProvider.list`. Settings UIs use this as the
# initial page; callers wanting more pass `limit` explicitly.
DEFAULT_LIST_LIMIT = 50


class MemoryProvider(Protocol):
    """Async interface every memory backend must implement.

    `key` is an opaque namespacing string. Callers use it to scope memory
    by user (`user:<user_id>`) or by background agent (`agent:<agent_id>`);
    see `user_key` / `agent_key`.
    """

    async def add(self, messages: list[MessageParam], key: str) -> None:
        """Persist a conversation turn under `key`. Fire-and-forget."""
        ...

    async def search(
        self, query: str, key: str, limit: int = 5
    ) -> list[MemorySearchHit]:
        """Return up to `limit` memories under `key` ranked by relevance to `query`."""
        ...

    async def list(
        self,
        key: str,
        limit: int = DEFAULT_LIST_LIMIT,
        offset: int = 0,
    ) -> list[MemoryRecord]:
        """Return memories stored under `key`, newest first.

        `limit` and `offset` are best-effort: providers SHOULD honour them,
        but callers must tolerate fewer rows being returned (e.g. a small
        backend that fetches all rows and slices in memory).
        """
        ...

    async def delete(self, memory_id: str) -> bool:
        """Delete a single memory by id. Returns True on success."""
        ...

    async def delete_all(self, key: str) -> int:
        """Delete every memory under `key`. Returns total rows purged."""
        ...
