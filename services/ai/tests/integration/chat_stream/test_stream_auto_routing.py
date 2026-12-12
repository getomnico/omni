"""Auto chats get their model once, on the first stream call."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from ulid import ULID

import routers.chat as chat_module
from db import ChatsRepository, MessagesRepository, UsersRepository
from db.models import Chat
from extensions import AIExtension
from extensions.registry import set_active_extensions
from provider_cache import ResolvedModel
from providers import (
    SAFE_DEFAULT_CONTEXT_WINDOW_TOKENS,
    ContextWindowInfo,
    TokenUsage,
)
from routers import chat_router
from routing import (
    FallbackReason,
    ModelTier,
    RoutingDecision,
    RoutingInput,
    TierDecision,
)
from state import AppState
from tests.helpers import GatedRecordingLLM, collect_sse_events
from tests.integration.chat_stream.support import _client
from tools.searcher_tool import SearcherTool

pytestmark = pytest.mark.integration

FRONTIER_FLAGS = {
    "simple_lookup": False,
    "multi_step_reasoning": True,
    "code_or_analysis": True,
    "combines_sources": True,
    "ambiguous": False,
}
FAST_FLAGS = {
    "simple_lookup": True,
    "multi_step_reasoning": False,
    "code_or_analysis": False,
    "combines_sources": False,
    "ambiguous": False,
}
BALANCED_FLAGS = {**FAST_FLAGS, "simple_lookup": False}

HARD_MESSAGE = (
    "Compare the churn numbers in the board deck with the finance sheet "
    "and write a Python forecast for next quarter"
)
LOOKUP_MESSAGE = "What is the link to the holiday calendar for 2027?"


@dataclass
class Workspace:
    user_id: str
    provider_id: str
    fast: str
    balanced: str
    frontier: str
    unrated: str


class FakeClassifier:
    """The secondary model. Each call takes the next reply; a gate holds a call."""

    provider_type = "test"

    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.prompts: list[str] = []
        self.gates: dict[int, asyncio.Event] = {}
        self.started = asyncio.Event()

    def hold(self, call_idx: int) -> asyncio.Event:
        gate = asyncio.Event()
        self.gates[call_idx] = gate
        return gate

    async def get_context_window_tokens(self) -> ContextWindowInfo:
        # The secondary model also compacts the chat.
        return ContextWindowInfo(
            tokens=SAFE_DEFAULT_CONTEXT_WINDOW_TOKENS, source="safe_default"
        )

    async def generate_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        *,
        model: str | None = None,
        reasoning: bool = True,
    ) -> tuple[str, TokenUsage]:
        call_idx = len(self.prompts)
        self.prompts.append(prompt)
        self.started.set()
        if call_idx in self.gates:
            await self.gates[call_idx].wait()
        reply = self.replies[min(call_idx, len(self.replies) - 1)]
        return reply, TokenUsage(input_tokens=120, output_tokens=30)


class DeadClassifier(FakeClassifier):
    def __init__(self) -> None:
        super().__init__([])

    async def generate_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        *,
        model: str | None = None,
        reasoning: bool = True,
    ) -> tuple[str, TokenUsage]:
        self.prompts.append(prompt)
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


@pytest.fixture
async def workspace(db_pool, _patch_db_pool, _patch_chat_config, _patch_timing):
    user = await UsersRepository().create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Routing Test User",
    )
    provider_id = str(ULID())
    ws = Workspace(
        user_id=user.id,
        provider_id=provider_id,
        fast=str(ULID()),
        balanced=str(ULID()),
        frontier=str(ULID()),
        unrated=str(ULID()),
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO model_providers (id, name, provider_type, config) "
            "VALUES ($1, 'routing test', 'anthropic', '{}'::jsonb)",
            provider_id,
        )
        await conn.executemany(
            "INSERT INTO models (id, model_provider_id, model_id, display_name, is_default) "
            "VALUES ($1, $2, $3, $4, $5)",
            [
                (ws.fast, provider_id, "claude-haiku-4-5", "Claude Haiku", False),
                (ws.balanced, provider_id, "claude-sonnet-4-6", "Claude Sonnet", True),
                (ws.frontier, provider_id, "claude-opus-4-8", "Claude Opus", False),
                (ws.unrated, provider_id, "in-house-llm", "In-house", False),
            ],
        )
    try:
        yield ws
    finally:
        async with db_pool.acquire() as conn:
            chat_ids = [
                r["id"]
                for r in await conn.fetch(
                    "SELECT id FROM chats WHERE user_id = $1", user.id
                )
            ]
        # Usage rows are written fire-and-forget and can land after the test.
        await asyncio.sleep(0.2)
        async with db_pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM token_usage_events WHERE chat_id = ANY($1::text[])",
                chat_ids,
            )
            await conn.execute(
                "DELETE FROM chat_messages WHERE chat_id = ANY($1::text[])", chat_ids
            )
            await conn.execute("DELETE FROM chats WHERE user_id = $1", user.id)
            await conn.execute("DELETE FROM uploads WHERE user_id = $1", user.id)
            await conn.execute(
                "DELETE FROM models WHERE model_provider_id = $1", provider_id
            )
            await conn.execute("DELETE FROM model_providers WHERE id = $1", provider_id)
            await conn.execute("DELETE FROM users WHERE id = $1", user.id)


@pytest.fixture
def no_extensions():
    set_active_extensions([])
    yield
    set_active_extensions([])


def _build_app(
    ws: Workspace,
    llm: GatedRecordingLLM,
    classifier: FakeClassifier,
    redis_client,
    vision: set[str] | None = None,
) -> FastAPI:
    vision_models = (
        vision if vision is not None else {ws.fast, ws.balanced, ws.frontier}
    )
    app = FastAPI()
    app.state = AppState()

    async def resolve_for_model(mid: str) -> ResolvedModel:
        return ResolvedModel(
            provider=llm,
            model_record_id=mid,
            model_name=mid,
            supports_vision=mid in vision_models,
        )

    async def resolve_secondary_or_default() -> ResolvedModel:
        return ResolvedModel(
            provider=classifier, model_record_id=ws.fast, model_name="classifier"
        )

    app.state.provider_cache.resolve_for_model = resolve_for_model
    app.state.provider_cache.resolve_secondary_or_default = resolve_secondary_or_default
    app.state.searcher_tool = SearcherTool()
    app.state.content_storage = None
    app.state.redis_client = redis_client
    app.state.memory_provider = None
    app.include_router(chat_router)
    return app


async def _auto_chat(ws: Workspace, content: str | list[dict]) -> str:
    chat = await ChatsRepository().create(user_id=ws.user_id)
    await MessagesRepository().create(chat.id, {"role": "user", "content": content})
    return chat.id


async def _chat(chat_id: str) -> Chat:
    chat = await ChatsRepository().get(chat_id)
    assert chat is not None
    return chat


@pytest.fixture
def decisions(caplog):
    """How each chat was routed, read from the log line route_chat writes."""
    caplog.set_level(logging.INFO, logger="services.model_routing")

    def read(chat_id: str) -> list[RoutingDecision]:
        return [
            RoutingDecision.model_validate_json(r.args[1])
            for r in caplog.records
            if r.msg == "Routed chat %s: %s" and r.args[0] == chat_id
        ]

    return read


def _selected(events) -> list[dict]:
    return [json.loads(data) for kind, data, _ in events if kind == "model_selected"]


def _terminal(events) -> str:
    return [e[0] for e in events if e[0] in ("end_of_stream", "stream_error")][-1]


async def _routing_usage_rows(db_pool, chat_id: str, expected: int) -> list:
    deadline = time.monotonic() + 5.0
    rows: list = []
    while time.monotonic() < deadline:
        async with db_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM token_usage_events "
                "WHERE chat_id = $1 AND purpose = 'model_routing'",
                chat_id,
            )
        if len(rows) >= expected:
            break
        await asyncio.sleep(0.05)
    return rows


class TestAutoRouting:
    @pytest.mark.asyncio
    async def test_routes_once_and_later_turns_keep_the_model(
        self, workspace, db_pool, redis_client, redis_keys, no_extensions, decisions
    ):
        ws = workspace
        chat_id = await _auto_chat(ws, HARD_MESSAGE)
        classifier = FakeClassifier([json.dumps(FRONTIER_FLAGS)])
        llm = GatedRecordingLLM([("text", "Here's the forecast.")], ws.frontier)
        app = _build_app(ws, llm, classifier, redis_client)

        async with _client(app) as client:
            first = await collect_sse_events(client, chat_id)
        assert _terminal(first) == "end_of_stream"
        assert _selected(first) == [
            {"modelId": ws.frontier, "displayName": "Claude Opus"}
        ]

        chat = await _chat(chat_id)
        [decision] = decisions(chat_id)
        assert chat.model_id == ws.frontier
        assert decision.router == "classifier"
        assert decision.tier == ModelTier.FRONTIER
        assert decision.model_tier == ModelTier.FRONTIER
        assert decision.flags is not None and decision.flags.combines_sources
        assert decision.fallbacks == []
        assert decision.model_id == ws.frontier
        assert HARD_MESSAGE in classifier.prompts[0]
        assert llm.calls[0]["model"] == ws.frontier

        rows = await _routing_usage_rows(db_pool, chat_id, expected=1)
        assert [(r["input_tokens"], r["output_tokens"]) for r in rows] == [(120, 30)]
        assert rows[0]["user_id"] == ws.user_id

        # A second turn whose message would route to Fast still uses Opus.
        leaf = (await MessagesRepository().get_active_path(chat_id))[-1]
        await MessagesRepository().create(
            chat_id, {"role": "user", "content": LOOKUP_MESSAGE}, parent_id=leaf.id
        )
        classifier.replies = [json.dumps(FAST_FLAGS)]
        async with _client(app) as client:
            second = await collect_sse_events(client, chat_id)
        assert _terminal(second) == "end_of_stream"
        assert len(classifier.prompts) == 1
        assert [c["model"] for c in llm.calls] == [ws.frontier, ws.frontier]
        assert _selected(second) == []
        assert len(decisions(chat_id)) == 1

    @pytest.mark.asyncio
    async def test_reconnect_during_routing_does_not_route_twice(
        self, workspace, redis_client, redis_keys, no_extensions, monkeypatch, decisions
    ):
        ws = workspace
        monkeypatch.setattr("routing.engine.ROUTER_TIMEOUT_SECONDS", 10)
        chat_id = await _auto_chat(ws, HARD_MESSAGE)
        # The first request's classifier stalls; the reconnect routes to Fast
        # and wins. The first request must then use Fast too.
        classifier = FakeClassifier(
            [json.dumps(FRONTIER_FLAGS), json.dumps(FAST_FLAGS)]
        )
        gate = classifier.hold(0)
        llm = GatedRecordingLLM([("text", "Done.")], ws.fast)
        app = _build_app(ws, llm, classifier, redis_client)

        async with _client(app) as client:
            first = asyncio.create_task(collect_sse_events(client, chat_id))
            await asyncio.wait_for(classifier.started.wait(), timeout=5)
            reconnect = await collect_sse_events(client, chat_id)
            assert (await _chat(chat_id)).model_id == ws.fast
            gate.set()
            first_events = await first

        assert _selected(reconnect)[0]["modelId"] == ws.fast
        assert _terminal(first_events) == "end_of_stream"
        assert len(classifier.prompts) == 2
        assert {c["model"] for c in llm.calls} == {ws.fast}

        assert (await _chat(chat_id)).model_id == ws.fast
        # Only the request that won the update logs a decision.
        assert [d.model_id for d in decisions(chat_id)] == [ws.fast]

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)
        assert len(classifier.prompts) == 2

    @pytest.mark.asyncio
    async def test_image_never_goes_to_a_model_without_vision(
        self, workspace, db_pool, redis_client, redis_keys, no_extensions, decisions
    ):
        ws = workspace
        content_id, upload_id = str(ULID()), str(ULID())
        async with db_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO content_blobs (id, content, size_bytes, storage_backend) "
                "VALUES ($1, $2, 4, 'postgres')",
                content_id,
                b"\x89PNG",
            )
            await conn.execute(
                "INSERT INTO uploads (id, user_id, content_id, filename, content_type, size_bytes) "
                "VALUES ($1, $2, $3, 'chart.png', 'image/png', 4)",
                upload_id,
                ws.user_id,
                content_id,
            )
        chat_id = await _auto_chat(
            ws,
            [
                {"type": "text", "text": "What does this chart show about signups?"},
                {
                    "type": "image",
                    "source": {"type": "omni_upload", "upload_id": upload_id},
                },
            ],
        )
        # Fast and Balanced can't see images, so a Fast verdict climbs to Opus.
        classifier = FakeClassifier([json.dumps(FAST_FLAGS)])
        llm = GatedRecordingLLM([("text", "Signups doubled.")], ws.frontier)
        app = _build_app(ws, llm, classifier, redis_client, vision={ws.frontier})

        try:
            async with _client(app) as client:
                events = await collect_sse_events(client, chat_id)
            assert _terminal(events) == "end_of_stream"
            chat = await _chat(chat_id)
            assert chat.model_id == ws.frontier
            [decision] = decisions(chat_id)
            assert decision.tier == ModelTier.FAST
            assert decision.model_tier == ModelTier.FRONTIER
            assert FallbackReason.TIER_EMPTY in decision.fallbacks
            assert "image/png" in classifier.prompts[0]
        finally:
            async with db_pool.acquire() as conn:
                await conn.execute("DELETE FROM uploads WHERE id = $1", upload_id)
                await conn.execute(
                    "DELETE FROM content_blobs WHERE id = $1", content_id
                )

    @pytest.mark.asyncio
    async def test_dead_secondary_model_falls_back_to_balanced_in_time(
        self, workspace, redis_client, redis_keys, no_extensions, monkeypatch, decisions
    ):
        ws = workspace
        monkeypatch.setattr("routing.engine.ROUTER_TIMEOUT_SECONDS", 0.3)
        chat_id = await _auto_chat(ws, LOOKUP_MESSAGE)
        classifier = DeadClassifier()
        llm = GatedRecordingLLM([("text", "Here it is.")], ws.balanced)
        app = _build_app(ws, llm, classifier, redis_client)

        started = time.monotonic()
        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)
        assert time.monotonic() - started < 5
        assert _terminal(events) == "end_of_stream"

        chat = await _chat(chat_id)
        [decision] = decisions(chat_id)
        assert decision.router == "default"
        assert decision.fallbacks == [FallbackReason.ROUTER_TIMEOUT]
        assert decision.tier == ModelTier.BALANCED
        assert chat.model_id == ws.balanced
        assert 300 <= decision.latency_ms < 2000

    @pytest.mark.asyncio
    async def test_timed_out_classifier_call_still_records_its_tokens(
        self,
        workspace,
        db_pool,
        redis_client,
        redis_keys,
        no_extensions,
        monkeypatch,
        decisions,
    ):
        ws = workspace
        monkeypatch.setattr("routing.engine.ROUTER_TIMEOUT_SECONDS", 0.3)
        chat_id = await _auto_chat(ws, LOOKUP_MESSAGE)
        classifier = FakeClassifier([json.dumps(FAST_FLAGS)])
        gate = classifier.hold(0)
        llm = GatedRecordingLLM([("text", "Here it is.")], ws.balanced)
        app = _build_app(ws, llm, classifier, redis_client)

        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)
        assert _terminal(events) == "end_of_stream"
        [decision] = decisions(chat_id)
        assert decision.fallbacks == [FallbackReason.ROUTER_TIMEOUT]
        assert await _routing_usage_rows(db_pool, chat_id, expected=0) == []

        gate.set()
        [row] = await _routing_usage_rows(db_pool, chat_id, expected=1)
        assert (row["input_tokens"], row["output_tokens"]) == (120, 30)
        assert row["latency_ms"] >= 300

    @pytest.mark.asyncio
    async def test_unparseable_classifier_reply_falls_back_to_balanced(
        self, workspace, db_pool, redis_client, redis_keys, no_extensions, decisions
    ):
        ws = workspace
        classifier = FakeClassifier(["I think this needs the big model."])
        chat_id = await _auto_chat(ws, LOOKUP_MESSAGE)
        llm = GatedRecordingLLM([("text", "Hi!")], ws.balanced)
        app = _build_app(ws, llm, classifier, redis_client)

        async with _client(app) as client:
            events = await collect_sse_events(client, chat_id)
        assert _terminal(events) == "end_of_stream"

        [decision] = decisions(chat_id)
        assert decision.router == "default"
        assert decision.fallbacks == [FallbackReason.ROUTER_ERROR]
        assert (await _chat(chat_id)).model_id == ws.balanced
        assert len(await _routing_usage_rows(db_pool, chat_id, expected=1)) == 1

    @pytest.mark.asyncio
    async def test_extension_router_replaces_the_classifier(
        self, workspace, redis_client, redis_keys, no_extensions, decisions
    ):
        ws = workspace

        class FrontierRouter:
            name = "always-frontier"

            async def route(self, routing_input: RoutingInput) -> TierDecision:
                return TierDecision(tier=ModelTier.FRONTIER)

        class RoutingExtension(AIExtension):
            id = "routing-test"
            router = FrontierRouter()

        set_active_extensions([RoutingExtension()])
        chat_id = await _auto_chat(ws, LOOKUP_MESSAGE)
        classifier = FakeClassifier([json.dumps(FAST_FLAGS)])
        llm = GatedRecordingLLM([("text", "Here.")], ws.frontier)
        app = _build_app(ws, llm, classifier, redis_client)

        async with _client(app) as client:
            await collect_sse_events(client, chat_id)

        chat = await _chat(chat_id)
        assert classifier.prompts == []
        assert chat.model_id == ws.frontier
        assert [d.router for d in decisions(chat_id)] == ["always-frontier"]


class TestManualChats:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("shadow", [False, True])
    async def test_manual_chat_is_not_routed(
        self, workspace, redis_client, redis_keys, no_extensions, monkeypatch, shadow
    ):
        ws = workspace
        monkeypatch.setattr(chat_module, "MODEL_ROUTING_SHADOW_MODE", shadow)
        chat = await ChatsRepository().create(user_id=ws.user_id, model_id=ws.fast)
        await MessagesRepository().create(
            chat.id, {"role": "user", "content": HARD_MESSAGE}
        )
        classifier = FakeClassifier([json.dumps(FRONTIER_FLAGS)])
        llm = GatedRecordingLLM([("text", "Sure.")], ws.fast)
        app = _build_app(ws, llm, classifier, redis_client)

        async with _client(app) as client:
            events = await collect_sse_events(client, chat.id)
        assert _terminal(events) == "end_of_stream"
        assert _selected(events) == []
        assert [c["model"] for c in llm.calls] == [ws.fast]

        if shadow:
            await asyncio.wait_for(classifier.started.wait(), timeout=5)
        assert len(classifier.prompts) == (1 if shadow else 0)

        assert (await _chat(chat.id)).model_id == ws.fast
