from dataclasses import dataclass

from asyncpg import Pool, Record

from .connection import get_db_pool
from .usage_rollup import usage_rows_sql


@dataclass
class UsageSummary:
    model_name: str | None
    provider_type: str
    purpose: str
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_cache_read_tokens: int
    total_cache_creation_tokens: int
    # Cache reads as a share of all input tokens. input_tokens holds only the
    # uncached input, so the total is input + cache reads + cache writes.
    # None when the rows have no input tokens at all.
    cache_hit_rate: float | None


class UsageRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def get_summary(
        self, time_zone: str, days: int = 30, user_id: str | None = None
    ) -> list[UsageSummary]:
        """LLM usage for the last ``days`` days, counted in ``time_zone``."""
        pool = await self._get_pool()
        user_filter = "AND user_id = $3" if user_id else ""
        query = f"""
            WITH usage AS ({usage_rows_sql("day", "$1")})
            SELECT model_name, provider_type, purpose,
                   SUM(request_count)::BIGINT AS call_count,
                   SUM(input_tokens)::BIGINT AS total_input_tokens,
                   SUM(output_tokens)::BIGINT AS total_output_tokens,
                   SUM(cache_read_tokens)::BIGINT AS total_cache_read_tokens,
                   SUM(cache_creation_tokens)::BIGINT AS total_cache_creation_tokens
            FROM usage
            WHERE kind = 'llm'
              -- Local midnight on the first day of the range.
              AND bucket >= ((NOW() AT TIME ZONE $1)::date - $2::int + 1)::timestamp
                            AT TIME ZONE $1
              {user_filter}
            GROUP BY model_name, provider_type, purpose
            ORDER BY total_input_tokens DESC
        """
        params: list[str | int] = [time_zone, days]
        if user_id:
            params.append(user_id)

        async with pool.acquire() as conn:
            rows = await conn.fetch(query, *params)

        return [
            UsageSummary(**row, cache_hit_rate=_cache_hit_rate(row)) for row in rows
        ]


def _cache_hit_rate(row: Record) -> float | None:
    total_input = (
        row["total_input_tokens"]
        + row["total_cache_read_tokens"]
        + row["total_cache_creation_tokens"]
    )
    if total_input == 0:
        return None
    return row["total_cache_read_tokens"] / total_input
