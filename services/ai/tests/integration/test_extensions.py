"""Extensions loaded through the ``omni_ai.extensions`` entry point group."""

from __future__ import annotations

import asyncio
import logging
import time

import asyncpg
import pytest
from ulid import ULID

import db.connection
from extensions import (
    ExtensionLoadError,
    UsageDeniedError,
    enforce_usage_gates,
    start_extensions,
)
from services.usage import UsageContext, UsagePurpose, track_usage
from state import AppState
from tests import fake_extensions
from tests.fake_extensions import loaded_extensions, register_entry_points

pytestmark = pytest.mark.integration


def _ctx(chat_id: str | None = None) -> UsageContext:
    return UsageContext(
        user_id=str(ULID()),
        model_id=str(ULID()),
        model_name="gate-test-model",
        provider_type="test",
        purpose=UsagePurpose.CHAT,
        chat_id=chat_id,
    )


async def _poll_ledger_row(db_pool, chat_id: str) -> asyncpg.Record:
    """Usage writes are fire-and-forget; poll until the row lands."""
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM token_usage_events WHERE chat_id = $1", chat_id
            )
        if row is not None:
            return row
        await asyncio.sleep(0.05)
    raise AssertionError(f"No ledger row for chat {chat_id}")


class TestLoader:
    async def test_no_extensions_installed(self, monkeypatch):
        app_state = AppState()
        register_entry_points(monkeypatch)
        await start_extensions(app_state)
        assert app_state.extensions == []
        await enforce_usage_gates(_ctx())

    async def test_loaded_extensions_are_kept_on_app_state(self, monkeypatch):
        app_state = AppState()
        async with loaded_extensions(
            monkeypatch, app_state, "AllowingExtension", "TeamEnricherExtension"
        ):
            assert [e.id for e in app_state.extensions] == [
                "allowing",
                "team-enricher",
            ]
        assert app_state.extensions == []

    @pytest.mark.parametrize(
        "name",
        ["MissingExtension", "NotAnExtension", "FailingStartupExtension"],
    )
    async def test_broken_extension_stops_startup(self, monkeypatch, caplog, name):
        app_state = AppState()
        register_entry_points(monkeypatch, name)
        with (
            caplog.at_level(logging.ERROR, logger="extensions.loader"),
            pytest.raises(ExtensionLoadError),
        ):
            await start_extensions(app_state)
        assert app_state.extensions == []
        assert "refusing to start" in caplog.text

    async def test_duplicate_ids_stop_startup(self, monkeypatch):
        register_entry_points(monkeypatch, "AllowingExtension", "AllowingExtension")
        with pytest.raises(ExtensionLoadError, match="Duplicate extension id"):
            await start_extensions(AppState())


class TestGate:
    async def test_deny_raises_with_reason_scope_and_reset(self, monkeypatch):
        async with loaded_extensions(
            monkeypatch, AppState(), "AllowingExtension", "DenyingExtension"
        ):
            ctx = _ctx()
            with pytest.raises(UsageDeniedError) as exc_info:
                await enforce_usage_gates(ctx)
            assert len(fake_extensions.gate_calls) == 2
            assert all(call is ctx for call in fake_extensions.gate_calls)
        decision = exc_info.value.decision
        assert decision.reason == fake_extensions.DENY_REASON
        assert decision.scope == fake_extensions.DENY_SCOPE
        assert decision.resets_at == fake_extensions.DENY_RESETS_AT

    async def test_raising_gate_allows_and_logs(self, monkeypatch, caplog):
        async with loaded_extensions(monkeypatch, AppState(), "RaisingGateExtension"):
            with caplog.at_level(logging.ERROR, logger="extensions.usage"):
                await enforce_usage_gates(_ctx())
            assert len(fake_extensions.gate_calls) == 1
        assert "'raising-gate' raised; allowing the call" in caplog.text

    async def test_slow_gate_allows_after_200ms_and_logs(self, monkeypatch, caplog):
        async with loaded_extensions(monkeypatch, AppState(), "SlowGateExtension"):
            with caplog.at_level(logging.ERROR, logger="extensions.usage"):
                started = time.monotonic()
                await enforce_usage_gates(_ctx())
                elapsed = time.monotonic() - started
        assert 0.2 <= elapsed < 1.0
        assert "took longer than 200 ms; allowing the call" in caplog.text


class TestEnricher:
    async def test_team_id_lands_on_ledger_row(self, db_pool, monkeypatch):
        monkeypatch.setattr(db.connection, "_db_pool", db_pool)
        chat_id = str(ULID())
        async with loaded_extensions(
            monkeypatch, AppState(), "RaisingEnricherExtension", "TeamEnricherExtension"
        ):
            track_usage(_ctx(chat_id), input_tokens=10, output_tokens=5)
            row = await _poll_ledger_row(db_pool, chat_id)
        assert row["team_id"] == fake_extensions.TEAM_ID

    async def test_raising_enricher_stores_null_team(
        self, db_pool, monkeypatch, caplog
    ):
        monkeypatch.setattr(db.connection, "_db_pool", db_pool)
        chat_id = str(ULID())
        async with loaded_extensions(
            monkeypatch, AppState(), "RaisingEnricherExtension"
        ):
            with caplog.at_level(logging.ERROR, logger="extensions.usage"):
                track_usage(_ctx(chat_id), input_tokens=10, output_tokens=5)
                row = await _poll_ledger_row(db_pool, chat_id)
        assert row["team_id"] is None
        assert "'raising-enricher' raised; storing no team" in caplog.text


class TestPromptEndpoint:
    async def test_deny_returns_429_with_reason(
        self, async_client, app_state, mock_llm_provider, monkeypatch
    ):
        async with loaded_extensions(monkeypatch, app_state, "DenyingExtension"):
            user_id = str(ULID())
            for stream in (False, True):
                response = await async_client.post(
                    "/prompt",
                    json={
                        "prompt": "Test",
                        "stream": stream,
                        "purpose": "search_summary",
                        "user_id": user_id,
                    },
                )
                assert response.status_code == 429
                assert response.json() == {"detail": fake_extensions.DENY_REASON}
            assert [c.purpose for c in fake_extensions.gate_calls] == [
                UsagePurpose.SEARCH_SUMMARY,
                UsagePurpose.SEARCH_SUMMARY,
            ]
            assert [c.user_id for c in fake_extensions.gate_calls] == [user_id] * 2
        mock_llm_provider.generate_response.assert_not_called()
