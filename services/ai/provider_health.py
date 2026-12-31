"""Which model providers are answering, as far as recent calls can tell.

Auto routing only picks models whose provider is up. Health comes from two
sources: failed chat calls, and probes. Routing waits briefly for a provider
it has never seen. After ``HEALTH_TTL_SECONDS`` a result is refreshed in the
background and the last known one is used meanwhile, so a slow provider never
holds up a chat, and one that comes back (for example after its credits are
topped up) is picked again soon.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable

from db.model_providers import ModelsRepository
from providers import ProviderError

logger = logging.getLogger(__name__)

HEALTH_TTL_SECONDS = 60.0
# How long routing waits for the first probe of a provider.
PROBE_WAIT_SECONDS = 2.0
# A probe still running after this has hung; its result is dropped.
PROBE_ABANDON_SECONDS = 30.0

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
        self._probes: dict[str, asyncio.Task[None]] = {}

    def status(self, provider_id: str) -> bool | None:
        """The last known result, however old, or None if never seen."""
        entry = self._seen.get(provider_id)
        return None if entry is None else entry[0]

    def is_stale(self, provider_id: str) -> bool:
        entry = self._seen.get(provider_id)
        return entry is None or self._clock() - entry[1] > HEALTH_TTL_SECONDS

    def record(self, provider_id: str, is_up: bool) -> None:
        self._seen[provider_id] = (is_up, self._clock())

    def start_probe(
        self, provider_id: str, check: Callable[[], Awaitable[bool]]
    ) -> asyncio.Task[None]:
        """Probe in the background; a probe already running is reused."""
        running = self._probes.get(provider_id)
        if running is not None:
            return running

        async def run() -> None:
            try:
                is_up = await asyncio.wait_for(check(), PROBE_ABANDON_SECONDS)
            except Exception:
                logger.warning(
                    "Health probe of provider %s failed to run",
                    provider_id,
                    exc_info=True,
                )
                return
            self.record(provider_id, is_up)

        task = asyncio.create_task(run())
        self._probes[provider_id] = task
        task.add_done_callback(lambda _: self._probes.pop(provider_id, None))
        return task


provider_health = ProviderHealth()


async def wait_for_probes(tasks: Iterable[asyncio.Task[None]]) -> None:
    """Wait up to ``PROBE_WAIT_SECONDS``; unfinished probes keep running."""
    pending = list(tasks)
    if pending:
        await asyncio.wait(pending, timeout=PROBE_WAIT_SECONDS)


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
