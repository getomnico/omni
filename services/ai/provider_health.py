"""Which model providers are answering, as far as recent calls can tell.

Auto routing only picks models whose provider is up. Health comes from two
sources: failed chat calls, and a probe before routing when nothing recent is
known. Both expire after ``HEALTH_TTL_SECONDS``, so a provider that comes back
(for example after its credits are topped up) is picked again within a minute.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from db.model_providers import ModelsRepository
from providers import ProviderError

logger = logging.getLogger(__name__)

HEALTH_TTL_SECONDS = 60.0
PROBE_TIMEOUT_SECONDS = 2.0

# Statuses that say the provider can't serve anyone: bad or revoked key, no
# credits, no access, rate or quota limit, or an outage.
_PROVIDER_LEVEL_STATUSES = frozenset({401, 402, 403, 429})


def is_provider_level_failure(error: ProviderError) -> bool:
    """False for errors tied to one request, such as a too-long prompt."""
    if error.is_context_overflow:
        return False
    status = error.status_code
    return status is None or status in _PROVIDER_LEVEL_STATUSES or status >= 500


class ProviderHealth:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        # provider id -> (is_up, when it was recorded)
        self._seen: dict[str, tuple[bool, float]] = {}

    def status(self, provider_id: str) -> bool | None:
        """True or False while a recent result exists, else None (unknown)."""
        entry = self._seen.get(provider_id)
        if entry is None:
            return None
        is_up, at = entry
        if self._clock() - at > HEALTH_TTL_SECONDS:
            del self._seen[provider_id]
            return None
        return is_up

    def record(self, provider_id: str, is_up: bool) -> None:
        self._seen[provider_id] = (is_up, self._clock())


provider_health = ProviderHealth()


async def probe(
    health: ProviderHealth,
    provider_id: str,
    check: Callable[[], Awaitable[bool]],
) -> None:
    """Run ``check`` and record the result. A slow or crashed probe records nothing."""
    try:
        is_up = await asyncio.wait_for(check(), timeout=PROBE_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.info("Health probe of provider %s timed out", provider_id)
        return
    except Exception:
        logger.warning(
            "Health probe of provider %s crashed", provider_id, exc_info=True
        )
        return
    health.record(provider_id, is_up)


async def record_call_failure(
    model_record_id: str, error: ProviderError, health: ProviderHealth = provider_health
) -> None:
    """Remember a failed chat call so Auto routing avoids the provider for a while."""
    if not is_provider_level_failure(error):
        return
    record = await ModelsRepository().get(model_record_id)
    if record is None:
        return
    logger.warning(
        "Provider %s failed a chat call (status %s); Auto routing will skip it",
        record.model_provider_id,
        error.status_code,
    )
    health.record(record.model_provider_id, False)
