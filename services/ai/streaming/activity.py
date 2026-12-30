"""Per-user feed of chat runs starting and ending.

omni-web subscribes to ``chat:events:{user_id}`` to keep the chat list current,
so the payload shape is a contract with ``web/src/lib/server/chat-events.ts``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from enum import Enum

from redis.asyncio import Redis

from streaming.persist import EndOfStreamReason, sse_event_data, sse_event_type

logger = logging.getLogger(__name__)

# Bounds how long an entry from a crashed worker lingers. Readers already skip
# entries whose run lock has expired.
_RUNNING_SET_TTL = 24 * 60 * 60

# Losing an unread or waiting mark only costs an indicator, so these may expire.
_MARK_TTL = 30 * 24 * 60 * 60

# A follow-up run can take the lock as soon as the last one releases it. From then
# on the chat's state is that run's to report, so the older run leaves it alone.
_SETTLE_SCRIPT = """
if redis.call('EXISTS', KEYS[2]) == 0 then
  redis.call('SREM', KEYS[1], ARGV[1])
  if ARGV[2] == 'needs_input' then
    redis.call('SADD', KEYS[3], ARGV[1])
    redis.call('EXPIRE', KEYS[3], ARGV[3])
  end
end
"""


class RunOutcome(str, Enum):
    COMPLETED = "completed"
    NEEDS_INPUT = "needs_input"
    FAILED = "failed"
    STOPPED = "stopped"


def _events_channel(user_id: str) -> str:
    return f"chat:events:{user_id}"


def _running_key(user_id: str) -> str:
    return f"chat:running:{user_id}"


def _unread_key(user_id: str) -> str:
    """Hash of chat id to the last message the user saw before an unread reply.

    omni-web reads and clears it (``web/src/lib/server/chat-events.ts``).
    """
    return f"chat:unread:{user_id}"


def _waiting_key(user_id: str) -> str:
    """Chats whose last run stopped to wait for the user's approval or input."""
    return f"chat:waiting:{user_id}"


def outcome_after(outcome: RunOutcome, event_str: str) -> RunOutcome:
    """Fold one produced SSE event into the run's outcome so far."""
    event_type = sse_event_type(event_str)
    if event_type == "stream_error":
        return RunOutcome.FAILED
    if event_type != "end_of_stream" or outcome is RunOutcome.FAILED:
        return outcome
    reason = EndOfStreamReason(json.loads(sse_event_data(event_str))["reason"])
    if reason in (
        EndOfStreamReason.APPROVAL_REQUIRED,
        EndOfStreamReason.OAUTH_REQUIRED,
    ):
        return RunOutcome.NEEDS_INPUT
    if reason is EndOfStreamReason.STOPPED:
        return RunOutcome.STOPPED
    return outcome


async def publish_run_started(redis_client: Redis, user_id: str, chat_id: str) -> None:
    try:
        await redis_client.sadd(_running_key(user_id), chat_id)
        await redis_client.expire(_running_key(user_id), _RUNNING_SET_TTL)
        # A new run means the user has responded, or moved on.
        await redis_client.srem(_waiting_key(user_id), chat_id)
        await redis_client.publish(
            _events_channel(user_id),
            json.dumps({"type": "run_started", "chatId": chat_id}),
        )
    except Exception:
        logger.warning(
            f"Failed to announce run start for chat {chat_id}", exc_info=True
        )


async def publish_run_finished(
    redis_client: Redis,
    user_id: str,
    chat_id: str,
    run_lock_key: str,
    outcome: RunOutcome,
    unread_after: str | None,
) -> None:
    try:
        await redis_client.eval(
            _SETTLE_SCRIPT,
            3,
            _running_key(user_id),
            run_lock_key,
            _waiting_key(user_id),
            chat_id,
            outcome.value,
            _MARK_TTL,
        )
        if unread_after is not None:
            # NX: an earlier reply that is still unread keeps the older position.
            await redis_client.hsetnx(_unread_key(user_id), chat_id, unread_after)
            await redis_client.expire(_unread_key(user_id), _MARK_TTL)
        await redis_client.publish(
            _events_channel(user_id),
            json.dumps(
                {"type": "run_finished", "chatId": chat_id, "outcome": outcome.value}
            ),
        )
    except Exception:
        logger.warning(f"Failed to announce run end for chat {chat_id}", exc_info=True)


async def publish_scheduled_tasks_changed(redis_client: Redis, user_id: str) -> None:
    """Have the user's open pages reload their scheduled tasks and runs."""
    try:
        await redis_client.publish(
            _events_channel(user_id), json.dumps({"type": "scheduled_tasks_changed"})
        )
    except Exception:
        logger.warning("Failed to announce changed scheduled tasks", exc_info=True)


async def clear_waiting(redis_client: Redis, user_id: str, chat_id: str) -> None:
    await redis_client.srem(_waiting_key(user_id), chat_id)


async def list_running_chats(
    redis_client: Redis, user_id: str, run_lock_key: Callable[[str], str]
) -> list[str]:
    chat_ids = sorted(await redis_client.smembers(_running_key(user_id)))
    return [c for c in chat_ids if await redis_client.exists(run_lock_key(c))]
