"""Memories recalled for the user messages of a chat.

Memories travel on the user message they were recalled for, not in the system
prompt, so the system prompt stays the same for every turn of a chat and the
provider can keep reusing its cached history. Each message's memories are
pinned in Redis the first time they are recalled, so the message renders the
same on later turns even though a fresh search could return something else.
"""

import json
from collections.abc import Awaitable, Iterable
from typing import cast

from anthropic.types import ContentBlockParam
from redis.asyncio import Redis

from db.models import ChatMessage
from memory import MemoryProvider

# Omni doesn't ask any provider for extended cache retention, so prompt caches
# last well under this. The TTL renews with every new message; after 24 idle
# hours older messages lose their memory blocks once and then stay stable.
PINNED_MEMORIES_TTL = 24 * 60 * 60
MEMORY_SEARCH_LIMIT = 5


def pinned_memories_key(chat_id: str) -> str:
    return f"chat:memories:{chat_id}"


def user_text(message: dict[str, object]) -> str | None:
    """The text a person wrote in ``message``, or None for anything else."""
    if message.get("role") != "user":
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content or None
    if not isinstance(content, list):
        return None
    texts = [
        block["text"]
        for block in cast(Iterable[ContentBlockParam], content)
        if block["type"] == "text"
    ]
    return " ".join(texts) or None


async def recall_memories(
    chat_id: str,
    chat_messages: list[ChatMessage],
    memory_provider: MemoryProvider,
    memory_key: str,
    redis_client: Redis | None,
) -> dict[str, list[str]]:
    """Memories for each user message of the chat, by message ID.

    Only the newest user message is searched for, and only once: its result,
    less any memory an earlier message already has, is pinned with those of
    earlier messages. Without Redis nothing is pinned, so
    only the newest message gets memories.
    """
    pinned: dict[str, list[str]] = {}
    key = pinned_memories_key(chat_id)
    if redis_client is not None:
        # redis-py types its commands for both its sync and async clients.
        stored = await cast(
            Awaitable[dict[bytes | str, bytes | str]], redis_client.hgetall(key)
        )
        pinned = {
            _decode(message_id): json.loads(memories)
            for message_id, memories in stored.items()
        }

    newest = next(
        (
            (msg.id, text)
            for msg in reversed(chat_messages)
            if (text := user_text(msg.message)) is not None
        ),
        None,
    )
    if newest is None or newest[0] in pinned:
        return pinned

    message_id, query = newest
    hits = await memory_provider.search(
        query=query, key=memory_key, limit=MEMORY_SEARCH_LIMIT
    )
    # The same memory is often found turn after turn. Each copy would cost
    # tokens on every later request, so a memory goes only on the first
    # message it was found for. Only messages on the active path count: an
    # edited or regenerated message leaves its old pin behind, but the model
    # never sees it.
    active_ids = {msg.id for msg in chat_messages}
    seen = {
        memory
        for pinned_id, earlier in pinned.items()
        if pinned_id in active_ids
        for memory in earlier
    }
    memories = [
        hit.record.text
        for hit in hits
        if hit.record.text and hit.record.text not in seen
    ]
    pinned[message_id] = memories
    if redis_client is not None:
        # Pinned even when empty, so the message never gains memories later.
        await cast(
            Awaitable[int], redis_client.hset(key, message_id, json.dumps(memories))
        )
        await redis_client.expire(key, PINNED_MEMORIES_TTL)
    return pinned


def _decode(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value
