"""Background job that deletes memory entries past their expiry."""

import asyncio
import logging

from memory import MemoryProvider

logger = logging.getLogger(__name__)

# Reads already skip expired entries, so this only reclaims space.
_INTERVAL_SECONDS = 60 * 60


async def run_memory_sweep(provider: MemoryProvider) -> None:
    while True:
        try:
            deleted = await provider.sweep_expired()
            if deleted:
                logger.info("Deleted %s expired memories", deleted)
        except Exception:
            logger.error("Memory sweep failed", exc_info=True)
        await asyncio.sleep(_INTERVAL_SECONDS)
