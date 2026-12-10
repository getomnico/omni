import logging
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from config import USAGE_TIMEZONE
from db.model_prices import ModelPrice, ModelPricesRepository, NewModelPrice
from db.usage import UsageRepository
from providers.types import ProviderType

logger = logging.getLogger(__name__)

router = APIRouter(tags=["usage"])


@router.get("/usage/summary")
async def get_usage_summary(
    days: int = Query(30, ge=1, le=365),
    user_id: str | None = Query(None),
):
    """Return aggregated token usage summary grouped by model, provider, and purpose."""
    repo = UsageRepository()
    summary = await repo.get_summary(USAGE_TIMEZONE, days=days, user_id=user_id)
    return {"period_days": days, "usage": [asdict(row) for row in summary]}


class ModelPriceResponse(BaseModel):
    id: str
    provider_type: str
    model_pattern: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cache_read_per_mtok: Decimal | None
    cache_write_per_mtok: Decimal | None
    per_request: Decimal | None
    source: str
    effective_from: datetime
    created_at: datetime


class ModelPriceListResponse(BaseModel):
    prices: list[ModelPriceResponse]


class CreatePriceOverrideRequest(BaseModel):
    provider_type: ProviderType
    model_pattern: str = Field(min_length=1)
    input_per_mtok: Decimal = Field(ge=0, max_digits=12, decimal_places=6)
    output_per_mtok: Decimal = Field(ge=0, max_digits=12, decimal_places=6)
    cache_read_per_mtok: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=6
    )
    cache_write_per_mtok: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=6
    )
    per_request: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=6
    )


def _to_response(price: ModelPrice) -> ModelPriceResponse:
    return ModelPriceResponse(**{**asdict(price), "source": price.source.value})


@router.get("/usage/prices", response_model=ModelPriceListResponse)
async def list_prices():
    prices = await ModelPricesRepository().list_all()
    return ModelPriceListResponse(prices=[_to_response(p) for p in prices])


@router.post("/usage/prices", response_model=ModelPriceResponse, status_code=201)
async def add_price_override(request: CreatePriceOverrideRequest):
    price = await ModelPricesRepository().add_admin_override(
        NewModelPrice(
            provider_type=request.provider_type.value,
            model_pattern=request.model_pattern,
            input_per_mtok=request.input_per_mtok,
            output_per_mtok=request.output_per_mtok,
            cache_read_per_mtok=request.cache_read_per_mtok,
            cache_write_per_mtok=request.cache_write_per_mtok,
            per_request=request.per_request,
        )
    )
    return _to_response(price)


@router.delete("/usage/prices/{price_id}", status_code=204)
async def delete_price_override(price_id: str):
    if not await ModelPricesRepository().delete_admin_override(price_id):
        raise HTTPException(status_code=404, detail="Admin price override not found")
