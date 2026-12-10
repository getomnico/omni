from dataclasses import dataclass
from datetime import date, timedelta

from asyncpg import Pool, Record

from .connection import get_db_pool
from .usage_rollup import usage_rows_sql


@dataclass
class UsageTotals:
    request_count: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    # Cache reads as a share of all input tokens. input_tokens holds only the
    # uncached input, so the total is input + cache reads + cache writes.
    # None when the rows have no input tokens at all.
    cache_hit_rate: float | None

    @staticmethod
    def zero() -> "UsageTotals":
        return UsageTotals(0, 0, 0, 0, 0, None)

    @staticmethod
    def from_row(row: Record) -> "UsageTotals":
        input_tokens = row["input_tokens"]
        cache_read_tokens = row["cache_read_tokens"]
        cache_creation_tokens = row["cache_creation_tokens"]
        total_input = input_tokens + cache_read_tokens + cache_creation_tokens
        return UsageTotals(
            request_count=row["request_count"],
            input_tokens=input_tokens,
            output_tokens=row["output_tokens"],
            cache_read_tokens=cache_read_tokens,
            cache_creation_tokens=cache_creation_tokens,
            cache_hit_rate=cache_read_tokens / total_input if total_input else None,
        )

    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_creation_tokens
        )


@dataclass
class ModelUsage:
    kind: str
    model_name: str | None
    provider_type: str
    usage: UsageTotals


@dataclass
class PurposeUsage:
    purpose: str
    usage: UsageTotals


@dataclass
class DailyUsage:
    day: date
    usage: UsageTotals


@dataclass
class UsageSummary:
    start: date
    end: date
    totals: UsageTotals
    by_model: list[ModelUsage]
    by_purpose: list[PurposeUsage]
    # One entry per day from start to end, including days with no usage.
    daily: list[DailyUsage]


# One statement with grouping sets, so the totals, both breakdowns and the
# daily series read the same rows: a row being rolled up while this runs can't
# be counted in one and missed in another.
_SUMMARY_SQL = """
    WITH usage AS ({rows})
    SELECT GROUPING(kind, model_name, provider_type) = 0 AS is_model,
           GROUPING(purpose) = 0 AS is_purpose,
           GROUPING(day) = 0 AS is_day,
           kind, model_name, provider_type, purpose, day,
           COALESCE(SUM(request_count), 0)::BIGINT AS request_count,
           COALESCE(SUM(input_tokens), 0)::BIGINT AS input_tokens,
           COALESCE(SUM(output_tokens), 0)::BIGINT AS output_tokens,
           COALESCE(SUM(cache_read_tokens), 0)::BIGINT AS cache_read_tokens,
           COALESCE(SUM(cache_creation_tokens), 0)::BIGINT AS cache_creation_tokens
    FROM (
        SELECT usage.*, (bucket AT TIME ZONE $1)::date AS day
        FROM usage
        -- Day buckets start at local midnight, so these bounds take whole days.
        WHERE bucket >= $2::date::timestamp AT TIME ZONE $1
          AND bucket < ($3::date + 1)::timestamp AT TIME ZONE $1
          {user_filter}
    ) ranged
    GROUP BY GROUPING SETS ((kind, model_name, provider_type), (purpose), (day), ())
"""


class UsageRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def get_summary(
        self, time_zone: str, start: date, end: date, user_id: str | None = None
    ) -> UsageSummary:
        """Usage from ``start`` to ``end``, both included, with days counted in
        ``time_zone``. Reads the daily totals, so the range must fall within
        their retention window."""
        if end < start:
            raise ValueError("end must not be before start")
        pool = await self._get_pool()
        user_filter = "AND user_id = $4" if user_id else ""
        query = _SUMMARY_SQL.format(
            rows=usage_rows_sql("day", "$1"), user_filter=user_filter
        )
        params: list[str | date] = [time_zone, start, end]
        if user_id:
            params.append(user_id)

        async with pool.acquire() as conn:
            rows = await conn.fetch(query, *params)

        totals = UsageTotals.zero()
        by_model: list[ModelUsage] = []
        by_purpose: list[PurposeUsage] = []
        by_day: dict[date, UsageTotals] = {}
        for row in rows:
            usage = UsageTotals.from_row(row)
            if row["is_model"]:
                by_model.append(
                    ModelUsage(
                        kind=row["kind"],
                        model_name=row["model_name"],
                        provider_type=row["provider_type"],
                        usage=usage,
                    )
                )
            elif row["is_purpose"]:
                by_purpose.append(PurposeUsage(purpose=row["purpose"], usage=usage))
            elif row["is_day"]:
                by_day[row["day"]] = usage
            else:
                totals = usage

        by_model.sort(key=lambda m: -m.usage.total_tokens())
        by_purpose.sort(key=lambda p: -p.usage.total_tokens())
        daily = [
            DailyUsage(day=day, usage=by_day.get(day) or UsageTotals.zero())
            for day in _days(start, end)
        ]
        return UsageSummary(
            start=start,
            end=end,
            totals=totals,
            by_model=by_model,
            by_purpose=by_purpose,
            daily=daily,
        )


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]
