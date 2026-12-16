"""Blocks a model provider's calls once it has used its monthly token allowance.

Checked before every model call, with the other usage gates. A provider with
no allowance is never blocked. Once one has used its allowance, its models
are blocked until the month ends in USAGE_TIMEZONE. The check reads the
database at most every few seconds per model, so a burst of calls can go a
little over before the block starts.

The check fails open: if the database can't be read, the call goes ahead.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from config import USAGE_TIMEZONE
from db.token_allowance import ProviderAllowance, TokenAllowanceRepository

logger = logging.getLogger(__name__)

ALLOWANCE_SCOPE = "monthly_token_allowance"
CACHE_SECONDS = 5.0


@dataclass(frozen=True)
class AllowanceExceeded:
    provider_name: str
    resets_at: datetime

    @property
    def reason(self) -> str:
        return f"The monthly token allowance for {self.provider_name} is used up."


def next_month_start(now: datetime, time_zone: str) -> datetime:
    """When the month after ``now`` starts, in ``time_zone``."""
    local = now.astimezone(ZoneInfo(time_zone))
    year, month = (
        (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
    )
    return datetime(year, month, 1, tzinfo=ZoneInfo(time_zone))


class TokenAllowanceGate:
    def __init__(
        self,
        repo: TokenAllowanceRepository | None = None,
        time_zone: str = USAGE_TIMEZONE,
        cache_seconds: float = CACHE_SECONDS,
    ):
        self._repo = repo or TokenAllowanceRepository()
        self._time_zone = time_zone
        self._cache_seconds = cache_seconds
        self._cache: dict[str, tuple[float, ProviderAllowance | None]] = {}

    async def check(self, model_id: str | None) -> AllowanceExceeded | None:
        """Why a call to this model is blocked, or None if it may go ahead."""
        if not model_id:
            return None
        allowance = await self._allowance(model_id)
        if allowance is None or not allowance.exhausted:
            return None
        return AllowanceExceeded(
            provider_name=allowance.provider_name,
            resets_at=next_month_start(datetime.now(ZoneInfo("UTC")), self._time_zone),
        )

    async def _allowance(self, model_id: str) -> ProviderAllowance | None:
        now = time.monotonic()
        cached = self._cache.get(model_id)
        if cached is not None and now - cached[0] < self._cache_seconds:
            return cached[1]
        try:
            allowance = await self._repo.for_model(model_id, self._time_zone)
        except Exception:
            logger.exception("Could not read the token allowance of model %s", model_id)
            return None
        self._cache[model_id] = (now, allowance)
        return allowance

    async def is_limited(self, model_id: str) -> bool:
        """Whether the model's provider has a monthly allowance. Work that
        isn't metered, such as memory, must not use such a model. A database
        error counts as limited."""
        try:
            return await self._repo.for_model(model_id, self._time_zone) is not None
        except Exception:
            logger.exception("Could not read the token allowance of model %s", model_id)
            return True

    def clear(self) -> None:
        self._cache.clear()


token_allowance_gate = TokenAllowanceGate()
