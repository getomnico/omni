from dataclasses import asdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException

from config import USAGE_DAILY_RETENTION_DAYS, USAGE_TIMEZONE
from db.usage import UsageRepository

router = APIRouter(tags=["usage"])

DEFAULT_RANGE_DAYS = 30
MAX_RANGE_DAYS = 366


@router.get("/usage/summary")
async def get_usage_summary(
    start: date | None = None,
    end: date | None = None,
    days: int | None = None,
    user_id: str | None = None,
):
    """Token usage from ``start`` to ``end``, both included, as days in
    USAGE_TIMEZONE. Instead of ``start``, ``days`` counts back from ``end``,
    which defaults to today. With neither, the range is the last 30 days.
    Returns totals, usage by model and by purpose, and one entry per day. Pass
    ``user_id`` for one user's usage."""
    if start is not None and days is not None:
        raise HTTPException(400, "pass start or days, not both")
    if days is not None and days < 1:
        raise HTTPException(400, "days must be at least 1")
    today = datetime.now(ZoneInfo(USAGE_TIMEZONE)).date()
    end = end or today
    start = start or end - timedelta(days=(days or DEFAULT_RANGE_DAYS) - 1)
    if end < start:
        raise HTTPException(400, "end must not be before start")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise HTTPException(400, f"the range can be at most {MAX_RANGE_DAYS} days")
    if start < today - timedelta(days=USAGE_DAILY_RETENTION_DAYS):
        raise HTTPException(
            400, f"daily usage is kept for {USAGE_DAILY_RETENTION_DAYS} days"
        )

    summary = await UsageRepository().get_summary(
        USAGE_TIMEZONE, start, end, user_id=user_id
    )
    return {"time_zone": USAGE_TIMEZONE, **asdict(summary)}
