"""Monthly token allowances of model providers, and what each has used.

A provider's usage this month is the month's rollup total for its models plus
the raw rows the rollup job hasn't added yet. A raw row is marked rolled up in
the same statement that adds it into the totals, and both sums are read in one
statement, so no row is counted twice or missed.

Every token counts: uncached input, output, and cache reads and writes.
"""

from dataclasses import dataclass

from asyncpg import Pool

from .connection import get_db_pool

_TOKENS = "input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens"

# $1 is the deployment time zone, which sets where a month starts.
_USED_THIS_MONTH = f"""
    COALESCE((
        SELECT SUM({_TOKENS}) FROM token_usage_rollups r
        WHERE r.grain = 'month'
          AND r.bucket = date_trunc('month', NOW(), $1)
          AND r.kind = 'llm'
          AND r.model_id IN (SELECT m.id FROM models m WHERE m.model_provider_id = mp.id)
    ), 0)
    + COALESCE((
        SELECT SUM({_TOKENS}) FROM token_usage_events e
        WHERE e.rolled_up_at IS NULL
          AND e.occurred_at >= date_trunc('month', NOW(), $1)
          AND e.kind = 'llm'
          AND e.model_id IN (SELECT m.id FROM models m WHERE m.model_provider_id = mp.id)
    ), 0)
"""


@dataclass(frozen=True)
class ProviderAllowance:
    provider_id: str
    provider_name: str
    allowance: int
    used: int

    @property
    def exhausted(self) -> bool:
        return self.used >= self.allowance


class TokenAllowanceRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def for_model(
        self, model_id: str, time_zone: str
    ) -> ProviderAllowance | None:
        """The allowance of the model's provider, or None if it has no limit."""
        pool = await self._get_pool()
        query = f"""
            SELECT mp.id, mp.name, mp.monthly_token_allowance AS allowance,
                   {_USED_THIS_MONTH} AS used
            FROM models mo
            JOIN model_providers mp ON mp.id = mo.model_provider_id
            WHERE mo.id = $2 AND mp.monthly_token_allowance IS NOT NULL
        """
        async with pool.acquire() as conn:
            row = await conn.fetchrow(query, time_zone, model_id)
        return _from_row(row) if row else None

    async def list_limited(self, time_zone: str) -> list[ProviderAllowance]:
        """Every active provider that has an allowance, with its usage this month."""
        pool = await self._get_pool()
        query = f"""
            SELECT mp.id, mp.name, mp.monthly_token_allowance AS allowance,
                   {_USED_THIS_MONTH} AS used
            FROM model_providers mp
            WHERE mp.is_deleted = FALSE AND mp.monthly_token_allowance IS NOT NULL
            ORDER BY mp.created_at
        """
        async with pool.acquire() as conn:
            rows = await conn.fetch(query, time_zone)
        return [_from_row(row) for row in rows]


def _from_row(row) -> ProviderAllowance:
    return ProviderAllowance(
        provider_id=row["id"].strip(),
        provider_name=row["name"],
        allowance=int(row["allowance"]),
        used=int(row["used"]),
    )
