"""Usage ledger rows written by chat streams."""

from __future__ import annotations

import asyncio
import time

import asyncpg
import pytest

from db import MessagesRepository
from db.usage_events import UsageEvent, UsageEventsRepository
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import (
    ScriptedActionHandler,
    _build_chat_app,
    _client,
    _install_scripted_registry,
)
from tools import ToolResult

pytestmark = pytest.mark.integration


async def _poll_ledger(
    db_pool, chat_id: str, expected_rows: int
) -> list[asyncpg.Record]:
    """Usage writes are fire-and-forget; poll until the rows land."""
    deadline = time.monotonic() + 5.0
    rows: list[asyncpg.Record] = []
    while time.monotonic() < deadline:
        async with db_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM token_usage_events WHERE chat_id = $1 AND purpose = 'chat'",
                chat_id,
            )
        if len(rows) >= expected_rows:
            break
        await asyncio.sleep(0.05)
    return rows


class TestUsageLedger:
    @pytest.mark.asyncio
    async def test_each_model_call_writes_one_ledger_row(
        self, seeded_chat, db_pool, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        handler = ScriptedActionHandler(
            requires_approval=False,
            results=[ToolResult(content=[{"type": "text", "text": "sent"}])],
        )
        _install_scripted_registry(monkeypatch, handler)
        llm = GatedRecordingLLM(
            [
                (
                    "tool_call",
                    {
                        "name": "gmail__send_email",
                        "input": {"to": "test@example.com"},
                        "id": "toolu_ledger",
                    },
                ),
                ("text", "Sent it."),
            ],
            model_id,
        )
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        assert [e[0] for e in events if e[0] in ("end_of_stream", "stream_error")][
            -1
        ] == "end_of_stream"
        assert len(llm.calls) == 2

        ledger_rows = await _poll_ledger(db_pool, chat_id, expected_rows=2)
        assert len(ledger_rows) == 2
        # The scripted tool call reports 10 in / 30 out, the text reply 10 / 10.
        assert sorted(
            (row["input_tokens"], row["output_tokens"]) for row in ledger_rows
        ) == [(10, 10), (10, 30)]
        for row in ledger_rows:
            assert row["kind"] == "llm"
            assert row["user_id"] == user_id
            assert row["model_id"] == model_id
            assert row["provider_type"] == "test"
            assert row["request_count"] == 1
            assert row["agent_id"] is None
            assert row["team_id"] is None
            assert row["cost_cents"] is None
            assert row["latency_ms"] is not None and row["latency_ms"] >= 0

    @pytest.mark.asyncio
    async def test_failed_ledger_write_does_not_fail_the_stream(
        self, seeded_chat, db_pool, redis_client, redis_keys, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        attempts: list[UsageEvent] = []

        async def failing_insert(_self, event: UsageEvent) -> None:
            attempts.append(event)
            raise RuntimeError("ledger unavailable")

        monkeypatch.setattr(UsageEventsRepository, "insert", failing_insert)
        llm = GatedRecordingLLM([("text", "Still answered.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)

        terminal = [e[0] for e in events if e[0] in ("end_of_stream", "stream_error")]
        assert terminal[-1] == "end_of_stream"
        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assert db_msgs[-1].message["role"] == "assistant"

        deadline = time.monotonic() + 5.0
        while not attempts and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert len(attempts) == 1
        assert attempts[0].input_tokens == 10
        assert await _poll_ledger(db_pool, chat_id, expected_rows=1) == []
