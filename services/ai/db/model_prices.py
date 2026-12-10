from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from asyncpg import Pool, Record
from ulid import ULID

from .connection import get_db_pool


class PriceSource(StrEnum):
    BUILTIN = "builtin"
    ADMIN = "admin"


@dataclass(frozen=True)
class ModelPrice:
    """Dollars per million tokens for one provider type and model pattern."""

    id: str
    provider_type: str
    model_pattern: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cache_read_per_mtok: Decimal | None
    cache_write_per_mtok: Decimal | None
    per_request: Decimal | None
    source: PriceSource
    effective_from: datetime
    created_at: datetime


@dataclass(frozen=True)
class NewModelPrice:
    provider_type: str
    model_pattern: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cache_read_per_mtok: Decimal | None = None
    cache_write_per_mtok: Decimal | None = None
    per_request: Decimal | None = None

    def same_prices_as(self, other: "ModelPrice | NewModelPrice") -> bool:
        return (
            self.input_per_mtok == other.input_per_mtok
            and self.output_per_mtok == other.output_per_mtok
            and self.cache_read_per_mtok == other.cache_read_per_mtok
            and self.cache_write_per_mtok == other.cache_write_per_mtok
            and self.per_request == other.per_request
        )


_COLUMNS = """
    id, provider_type, model_pattern, input_per_mtok, output_per_mtok,
    cache_read_per_mtok, cache_write_per_mtok, per_request, source,
    effective_from, created_at
"""

# Any value works as the lock key as long as every omni-ai replica uses the same one.
_SYNC_LOCK_KEY = 7_204_122


def _to_price(row: Record) -> ModelPrice:
    return ModelPrice(
        id=row["id"],
        provider_type=row["provider_type"],
        model_pattern=row["model_pattern"],
        input_per_mtok=row["input_per_mtok"],
        output_per_mtok=row["output_per_mtok"],
        cache_read_per_mtok=row["cache_read_per_mtok"],
        cache_write_per_mtok=row["cache_write_per_mtok"],
        per_request=row["per_request"],
        source=PriceSource(row["source"]),
        effective_from=row["effective_from"],
        created_at=row["created_at"],
    )


class ModelPricesRepository:
    def __init__(self, pool: Pool | None = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def list_for_provider(self, provider_type: str) -> list[ModelPrice]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {_COLUMNS} FROM model_prices WHERE provider_type = $1",
                provider_type,
            )
        return [_to_price(row) for row in rows]

    async def list_all(self) -> list[ModelPrice]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS} FROM model_prices
                ORDER BY provider_type, model_pattern, effective_from DESC
                """
            )
        return [_to_price(row) for row in rows]

    async def add_admin_override(
        self, price: NewModelPrice, effective_from: datetime | None = None
    ) -> ModelPrice:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                INSERT INTO model_prices (
                    id, provider_type, model_pattern, input_per_mtok, output_per_mtok,
                    cache_read_per_mtok, cache_write_per_mtok, per_request,
                    source, effective_from
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'admin', COALESCE($9, NOW()))
                RETURNING {_COLUMNS}
                """,
                str(ULID()),
                price.provider_type,
                price.model_pattern,
                price.input_per_mtok,
                price.output_per_mtok,
                price.cache_read_per_mtok,
                price.cache_write_per_mtok,
                price.per_request,
                effective_from,
            )
        return _to_price(row)

    async def delete_admin_override(self, price_id: str) -> bool:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM model_prices WHERE id = $1 AND source = 'admin'",
                price_id,
            )
        return result == "DELETE 1"

    async def sync_builtin(self, prices: list[NewModelPrice]) -> int:
        """Insert a builtin row for each price that is new or changed.

        Returns the number of rows inserted. Admin rows are never touched.
        """
        pool = await self._get_pool()
        inserted = 0
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _SYNC_LOCK_KEY)
                rows = await conn.fetch(
                    f"""
                    SELECT DISTINCT ON (provider_type, model_pattern) {_COLUMNS}
                    FROM model_prices
                    WHERE source = 'builtin'
                    ORDER BY provider_type, model_pattern, effective_from DESC
                    """
                )
                latest = {
                    (row["provider_type"], row["model_pattern"]): _to_price(row)
                    for row in rows
                }
                for price in prices:
                    current = latest.get((price.provider_type, price.model_pattern))
                    if current is not None and price.same_prices_as(current):
                        continue
                    await conn.execute(
                        """
                        INSERT INTO model_prices (
                            id, provider_type, model_pattern, input_per_mtok,
                            output_per_mtok, cache_read_per_mtok, cache_write_per_mtok,
                            per_request, source, effective_from
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'builtin', NOW())
                        """,
                        str(ULID()),
                        price.provider_type,
                        price.model_pattern,
                        price.input_per_mtok,
                        price.output_per_mtok,
                        price.cache_read_per_mtok,
                        price.cache_write_per_mtok,
                        price.per_request,
                    )
                    inserted += 1
        return inserted
