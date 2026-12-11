from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from asyncpg import Pool
from ulid import ULID

from .connection import get_db_pool


class UsageEventKind(StrEnum):
    LLM = "llm"
    EMBEDDING = "embedding"


@dataclass
class UsageEvent:
    kind: UsageEventKind
    purpose: str
    provider_type: str
    user_id: str | None = None
    chat_id: str | None = None
    agent_id: str | None = None
    agent_run_id: str | None = None
    subagent_run_id: str | None = None
    team_id: str | None = None
    model_id: str | None = None
    model_name: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    request_count: int = 1
    latency_ms: int | None = None
    cost_cents: Decimal | None = None
    price_id: str | None = None
    occurred_at: datetime | None = None
    id: str = field(default_factory=lambda: str(ULID()))


class UsageEventsRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def insert(self, event: UsageEvent) -> None:
        pool = await self._get_pool()
        query = """
            INSERT INTO token_usage_events (
                id, occurred_at, kind, purpose,
                user_id, chat_id, agent_id, agent_run_id, team_id,
                model_id, model_name, provider_type,
                input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
                request_count, latency_ms, cost_cents, price_id, subagent_run_id
            )
            VALUES (
                $1, COALESCE($2, NOW()), $3, $4,
                $5, $6, $7, $8, $9,
                $10, $11, $12,
                $13, $14, $15, $16,
                $17, $18, $19, $20, $21
            )
        """
        async with pool.acquire() as conn:
            await conn.execute(
                query,
                event.id,
                event.occurred_at,
                event.kind.value,
                event.purpose,
                event.user_id,
                event.chat_id,
                event.agent_id,
                event.agent_run_id,
                event.team_id,
                event.model_id,
                event.model_name,
                event.provider_type,
                event.input_tokens,
                event.output_tokens,
                event.cache_read_tokens,
                event.cache_creation_tokens,
                event.request_count,
                event.latency_ms,
                event.cost_cents,
                event.price_id,
                event.subagent_run_id,
            )
