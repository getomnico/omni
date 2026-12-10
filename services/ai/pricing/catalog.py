import logging
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

from db.model_prices import ModelPricesRepository, NewModelPrice
from providers.types import ProviderType

from .lookup import CallCost, CallTokens, compute_cost_cents, select_price

logger = logging.getLogger(__name__)

PRICE_FILE = Path(__file__).parent / "prices.json"


class PriceFileEntry(BaseModel):
    provider_type: ProviderType
    model: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cache_read_per_mtok: Decimal | None = None
    cache_write_per_mtok: Decimal | None = None
    per_request: Decimal | None = None
    note: str | None = None


class PriceFile(BaseModel):
    last_updated: str
    sources: dict[ProviderType, str]
    prices: list[PriceFileEntry]


def load_price_file(path: Path = PRICE_FILE) -> PriceFile:
    return PriceFile.model_validate_json(path.read_text())


async def sync_builtin_prices(
    repo: ModelPricesRepository | None = None, path: Path = PRICE_FILE
) -> int:
    price_file = load_price_file(path)
    inserted = await (repo or ModelPricesRepository()).sync_builtin(
        [
            NewModelPrice(
                provider_type=entry.provider_type.value,
                model_pattern=entry.model,
                input_per_mtok=entry.input_per_mtok,
                output_per_mtok=entry.output_per_mtok,
                cache_read_per_mtok=entry.cache_read_per_mtok,
                cache_write_per_mtok=entry.cache_write_per_mtok,
                per_request=entry.per_request,
            )
            for entry in price_file.prices
        ]
    )
    logger.info(
        "Synced model prices from %s (last updated %s): %d new or changed",
        path.name,
        price_file.last_updated,
        inserted,
    )
    return inserted


async def price_call(
    provider_type: str,
    model_name: str | None,
    tokens: CallTokens,
    repo: ModelPricesRepository | None = None,
    at: datetime | None = None,
) -> CallCost | None:
    """Cost of a call in US cents, or None when no price is known."""
    if model_name is None:
        return None
    # A pricing failure must not lose the ledger row, so it leaves the cost unknown.
    try:
        prices = await (repo or ModelPricesRepository()).list_for_provider(
            provider_type
        )
        price = select_price(prices, model_name, at or datetime.now(UTC))
        if price is None:
            return None
        return CallCost(
            cost_cents=compute_cost_cents(price, tokens),
            price_id=price.id,
        )
    except Exception:
        logger.warning("Failed to price model call", exc_info=True)
        return None
