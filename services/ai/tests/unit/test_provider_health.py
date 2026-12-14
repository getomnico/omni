import asyncio

import pytest

import provider_health
from provider_health import (
    HEALTH_TTL_SECONDS,
    ProviderHealth,
    is_provider_level_failure,
)
from providers import ProviderError, ProviderType
from routing import FallbackReason, ModelTier
from routing.selection import RoutableModel
from services.model_routing import filter_available_models


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Provider:
    def __init__(self, up: bool, delay: float = 0.0) -> None:
        self.up = up
        self.delay = delay
        self.checks = 0

    async def health_check(self, *, model: str | None = None) -> bool:
        self.checks += 1
        await asyncio.sleep(self.delay)
        return self.up


class _Resolved:
    def __init__(self, provider: _Provider) -> None:
        self.provider = provider
        self.model_name = "m"


class _Cache:
    def __init__(self, providers: dict[str, _Provider]) -> None:
        self.providers = providers

    async def resolve_for_model(self, record_id: str) -> _Resolved:
        return _Resolved(self.providers[record_id])


def _model(record_id: str, provider_id: str) -> RoutableModel:
    return RoutableModel(
        record_id=record_id,
        provider_id=provider_id,
        display_name=record_id,
        tier=ModelTier.BALANCED,
        score=50,
        supports_vision=True,
        context_tokens=None,
        is_default=False,
    )


def _error(status: int | None, overflow: bool = False) -> ProviderError:
    return ProviderError(
        "boom",
        provider_type=ProviderType.ANTHROPIC,
        status_code=status,
        is_context_overflow=overflow,
    )


def test_status_outlives_the_ttl_but_goes_stale():
    clock = _Clock()
    health = ProviderHealth(clock)
    assert health.status("p") is None
    assert health.is_stale("p")
    health.record("p", False)
    assert health.status("p") is False
    assert not health.is_stale("p")
    clock.now = HEALTH_TTL_SECONDS + 1
    assert health.status("p") is False
    assert health.is_stale("p")


@pytest.mark.parametrize(
    "error,expected",
    [
        (_error(401), True),
        (_error(402), True),
        (_error(429), True),
        (_error(503), True),
        (_error(None), True),
        (_error(400), False),
        (_error(404), False),
        (_error(400, overflow=True), False),
    ],
)
def test_provider_level_failure(error, expected):
    assert is_provider_level_failure(error) is expected


@pytest.mark.asyncio
async def test_crashed_probe_records_nothing():
    health = ProviderHealth()

    async def crash() -> bool:
        raise RuntimeError

    await health.start_probe("p", crash)
    assert health.status("p") is None


@pytest.mark.asyncio
async def test_slow_first_probe_finishes_in_the_background(monkeypatch):
    monkeypatch.setattr(provider_health, "PROBE_WAIT_SECONDS", 0.05)
    provider = _Provider(False, delay=0.2)
    health = ProviderHealth()
    models = [_model("a", "pa")]

    available, _ = await filter_available_models(
        _Cache({"a": provider}), models, health
    )
    assert available == models  # unknown while the probe runs
    assert health.status("pa") is None

    await asyncio.sleep(0.3)
    assert health.status("pa") is False


@pytest.mark.asyncio
async def test_stale_result_is_used_while_it_refreshes():
    clock = _Clock()
    health = ProviderHealth(clock)
    health.record("pa", False)
    clock.now = HEALTH_TTL_SECONDS + 1
    health.record("pb", True)
    provider = _Provider(True)
    models = [_model("a", "pa"), _model("b", "pb")]

    available, _ = await filter_available_models(
        _Cache({"a": provider, "b": provider}), models, health
    )
    assert [m.record_id for m in available] == ["b"]  # old result still applies

    await asyncio.sleep(0.05)
    assert health.status("pa") is True  # refreshed for the next chat


@pytest.mark.asyncio
async def test_models_of_a_down_provider_are_dropped():
    up, down = _Provider(True), _Provider(False)
    cache = _Cache({"a": up, "b": down, "c": up})
    models = [_model("a", "pa"), _model("b", "pb"), _model("c", "pa")]

    available, fallbacks = await filter_available_models(
        cache, models, ProviderHealth()
    )

    assert [m.record_id for m in available] == ["a", "c"]
    assert fallbacks == []
    assert up.checks == 1  # one probe per provider


@pytest.mark.asyncio
async def test_recent_result_skips_the_probe():
    provider = _Provider(True)
    health = ProviderHealth()
    health.record("pa", False)

    available, _ = await filter_available_models(
        _Cache({"a": provider, "b": provider}),
        [_model("a", "pa"), _model("b", "pb")],
        health,
    )

    assert [m.record_id for m in available] == ["b"]
    assert provider.checks == 1


@pytest.mark.asyncio
async def test_all_providers_down_keeps_every_model():
    down = _Provider(False)
    models = [_model("a", "pa"), _model("b", "pb")]

    available, fallbacks = await filter_available_models(
        _Cache({"a": down, "b": down}), models, ProviderHealth()
    )

    assert available == models
    assert fallbacks == [FallbackReason.ALL_PROVIDERS_DOWN]


@pytest.mark.asyncio
async def test_record_call_failure_marks_the_models_provider(monkeypatch):
    class _Record:
        model_provider_id = "pa"

    class _Repo:
        async def get(self, model_record_id: str) -> _Record:
            return _Record()

    monkeypatch.setattr(provider_health, "ModelsRepository", _Repo)
    health = ProviderHealth()

    await provider_health.record_call_failure("a", _error(400), health)
    assert health.status("pa") is None
    await provider_health.record_call_failure("a", _error(402), health)
    assert health.status("pa") is False
