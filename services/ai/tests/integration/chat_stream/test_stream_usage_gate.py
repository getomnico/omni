"""Usage gates from extensions applied to chat streams."""

from __future__ import annotations

import json

import pytest

from db import MessagesRepository
from services.usage import UsagePurpose
from tests import fake_extensions
from tests.fake_extensions import loaded_extensions
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _build_chat_app, _client

pytestmark = pytest.mark.integration


class TestUsageGate:
    async def test_deny_ends_turn_with_typed_error_and_no_model_call(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Should never be sent.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)
        async with loaded_extensions(monkeypatch, app.state, "DenyingExtension"):
            async with _client(app) as client:
                events = await collect_sse_events(client, chat_id)
            [gate_call] = fake_extensions.gate_calls

        assert len(llm.calls) == 0
        assert gate_call.purpose == UsagePurpose.CHAT
        assert gate_call.user_id == user_id
        assert gate_call.chat_id == chat_id

        assert events[-1][0] == "stream_error"
        expected_error = {
            "message": fake_extensions.DENY_REASON,
            "usageDenied": {
                "reason": fake_extensions.DENY_REASON,
                "scope": fake_extensions.DENY_SCOPE,
                "resetsAt": "2026-12-11T00:00:00+00:00",
            },
        }
        assert json.loads(events[-1][1]) == expected_error

        db_msgs = await MessagesRepository().get_active_path(chat_id)
        assert db_msgs[-1].error == expected_error

    async def test_allowing_gate_leaves_turn_unchanged(
        self, seeded_chat, redis_client, redis_keys, monkeypatch
    ):
        chat_id, _user_id, model_id = seeded_chat
        llm = GatedRecordingLLM([("text", "Allowed.")], model_id)
        app = _build_chat_app(llm, redis_client, model_id)
        async with loaded_extensions(monkeypatch, app.state, "AllowingExtension"):
            async with _client(app) as client:
                events = await collect_sse_events(client, chat_id)
            assert len(fake_extensions.gate_calls) == 1

        assert events[-1][0] == "end_of_stream"
        assert len(llm.calls) == 1
