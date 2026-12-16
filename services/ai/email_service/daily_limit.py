"""A daily cap on the default sender (EMAIL_SMTP_*), counted in Redis with omni-web."""

import logging
import os
from datetime import datetime, timezone

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)


def daily_limit() -> int:
    """EMAIL_DAILY_LIMIT, or 0 for no limit."""
    try:
        return max(0, int(os.environ.get("EMAIL_DAILY_LIMIT") or 0))
    except ValueError:
        return 0


def daily_count_key(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"email:default-sender:{now.strftime('%Y-%m-%d')}"


async def take_daily_slot(
    limit: int, redis_client: aioredis.Redis | None = None
) -> bool:
    """Counts one email against today's limit. False means the limit is reached or Redis is down."""
    client = redis_client
    try:
        client = client or aioredis.from_url(os.environ["REDIS_URL"])
        key = daily_count_key()
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, 2 * 24 * 60 * 60)
        if count > limit:
            logger.warning("Daily email limit of %d reached, not sending", limit)
            return False
        return True
    except Exception as e:
        logger.error("Could not check the daily email limit: %s", e)
        return False
    finally:
        if redis_client is None and client is not None:
            await client.aclose()
