"""Integration tests for the /prompt endpoint."""

import asyncio
import time

import asyncpg
import pytest
from anthropic.types import (
    Message,
    MessageDeltaUsage,
    RawContentBlockDeltaEvent,
    RawMessageDeltaEvent,
    RawMessageStartEvent,
    TextDelta,
    Usage,
)
from anthropic.types.raw_message_delta_event import Delta
from ulid import ULID

import db.connection
from providers import TokenUsage


async def _poll_ledger_rows(
    db_pool, purpose: str, user_id: str | None
) -> list[asyncpg.Record]:
    """Usage writes are fire-and-forget; poll until a row lands."""
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        async with db_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM token_usage_events "
                "WHERE purpose = $1 AND user_id IS NOT DISTINCT FROM $2",
                purpose,
                user_id,
            )
        if rows:
            return rows
        await asyncio.sleep(0.05)
    raise AssertionError(f"No ledger row for purpose {purpose} and user {user_id}")


async def _stream_with_usage(*args, **kwargs):
    yield RawMessageStartEvent(
        type="message_start",
        message=Message(
            id="msg_test",
            type="message",
            role="assistant",
            model="mock-model",
            content=[],
            usage=Usage(input_tokens=11, output_tokens=1),
        ),
    )
    yield RawContentBlockDeltaEvent(
        type="content_block_delta",
        index=0,
        delta=TextDelta(type="text_delta", text="Streamed response"),
    )
    yield RawMessageDeltaEvent(
        type="message_delta",
        delta=Delta(),
        usage=MessageDeltaUsage(output_tokens=7),
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("stream", "purpose", "with_user", "input_tokens", "output_tokens"),
    [
        (True, "search_summary", True, 11, 7),
        (False, "search_summary", True, 10, 20),
        (True, "suggested_questions", False, 11, 7),
        (False, "suggested_questions", False, 10, 20),
    ],
)
async def test_prompt_records_one_ledger_row(
    async_client,
    mock_llm_provider,
    db_pool,
    monkeypatch,
    stream,
    purpose,
    with_user,
    input_tokens,
    output_tokens,
):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM token_usage_events")
    mock_llm_provider.provider_type = "test"
    mock_llm_provider.stream_response = _stream_with_usage
    mock_llm_provider.generate_response.return_value = (
        "Response",
        TokenUsage(input_tokens=10, output_tokens=20),
    )
    user_id = str(ULID()) if with_user else None
    body = {"prompt": "Test", "stream": stream, "purpose": purpose}
    if user_id:
        body["user_id"] = user_id

    response = await async_client.post("/prompt", json=body)
    assert response.status_code == 200

    rows = await _poll_ledger_rows(db_pool, purpose, user_id)
    assert len(rows) == 1
    [row] = rows
    assert row["input_tokens"] == input_tokens
    assert row["output_tokens"] == output_tokens
    assert row["chat_id"] is None
    assert row["agent_run_id"] is None
    assert row["cost_cents"] is None


@pytest.mark.integration
async def test_prompt_passes_parameters_to_provider(async_client, mock_llm_provider):
    """Verify max_tokens is passed to the provider; sampling params are not."""
    await async_client.post(
        "/prompt",
        json={
            "prompt": "Test",
            "stream": False,
            "max_tokens": 100,
            "purpose": "search_summary",
        },
    )

    # Verify mock was called with correct params
    mock_llm_provider.generate_response.assert_called_once()
    call_kwargs = mock_llm_provider.generate_response.call_args.kwargs
    assert call_kwargs["max_tokens"] == 100
    assert "temperature" not in call_kwargs
    assert "top_p" not in call_kwargs


@pytest.mark.integration
async def test_prompt_missing_prompt_field_returns_422(async_client):
    """Missing required 'prompt' field should return validation error."""
    response = await async_client.post(
        "/prompt", json={"stream": False, "purpose": "search_summary"}
    )
    assert response.status_code == 422


@pytest.mark.integration
@pytest.mark.parametrize("purpose", [None, "chat", "something_else"])
async def test_prompt_missing_or_unknown_purpose_returns_422(
    async_client, mock_llm_provider, purpose
):
    body = {"prompt": "Test", "stream": False}
    if purpose:
        body["purpose"] = purpose

    response = await async_client.post("/prompt", json=body)

    assert response.status_code == 422
    mock_llm_provider.generate_response.assert_not_called()
