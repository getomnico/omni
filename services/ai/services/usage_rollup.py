"""Background job that rolls raw usage up into the usage totals and ages it out."""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from config import (
    USAGE_DAILY_RETENTION_DAYS,
    USAGE_EVENTS_RETENTION_DAYS,
    USAGE_HOURLY_RETENTION_DAYS,
    USAGE_ROLLUP_INTERVAL_SECONDS,
    USAGE_TIMEZONE,
)
from db.usage_rollup import (
    UsageRollupRepository,
    delete_rolled_up_events,
    expire_totals,
    oldest_unrolled_at,
    roll_up_batch,
)

logger = logging.getLogger(__name__)

_BATCH_SIZE = 10_000
# Stop a run after this long so one slow run can't hold the job for minutes.
_RUN_BUDGET_SECONDS = 30
# Raw rows should be rolled up within a minute or two; older means the job is stuck.
_STALE_UNROLLED = timedelta(hours=1)


@dataclass
class RollupSettings:
    time_zone: str = USAGE_TIMEZONE
    events_retention: timedelta = timedelta(days=USAGE_EVENTS_RETENTION_DAYS)
    hourly_retention: timedelta = timedelta(days=USAGE_HOURLY_RETENTION_DAYS)
    daily_retention: timedelta = timedelta(days=USAGE_DAILY_RETENTION_DAYS)
    batch_size: int = _BATCH_SIZE
    run_budget_seconds: float = _RUN_BUDGET_SECONDS


async def run_once(
    repo: UsageRollupRepository, settings: RollupSettings, now: datetime
) -> None:
    """One pass: roll up new raw rows, delete aged raw rows, expire old totals.

    Each step commits on its own, so a failure in a later step never undoes an
    earlier one, and anything left over is picked up by the next pass.
    """
    deadline = time.monotonic() + settings.run_budget_seconds
    pool = await repo.get_pool()
    async with pool.acquire() as conn:
        while time.monotonic() < deadline:
            rolled = await roll_up_batch(conn, settings.batch_size, settings.time_zone)
            if not rolled:
                break

        oldest = await oldest_unrolled_at(conn)
        if oldest is not None and now - oldest > _STALE_UNROLLED:
            logger.warning(
                "Usage rollup is behind: oldest unrolled row is from %s", oldest
            )

        steps = [
            lambda: delete_rolled_up_events(
                conn, now - settings.events_retention, settings.batch_size
            ),
            lambda: expire_totals(
                conn,
                "hour",
                now - settings.hourly_retention,
                settings.batch_size,
            ),
            lambda: expire_totals(
                conn, "day", now - settings.daily_retention, settings.batch_size
            ),
        ]
        for step in steps:
            while time.monotonic() < deadline:
                if await step() < settings.batch_size:
                    break


async def run_usage_rollup() -> None:
    settings = RollupSettings()
    logger.info(
        "Usage rollup started (interval=%ss, time_zone=%s)",
        USAGE_ROLLUP_INTERVAL_SECONDS,
        settings.time_zone,
    )
    repo = UsageRollupRepository()
    while True:
        try:
            await run_once(repo, settings, datetime.now(UTC))
        except Exception:
            logger.error("Usage rollup pass failed", exc_info=True)
        await asyncio.sleep(USAGE_ROLLUP_INTERVAL_SECONDS)
