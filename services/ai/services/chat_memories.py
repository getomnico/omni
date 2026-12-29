"""The memory block of a chat: what is remembered, as of the chat's first turn.

The block is rendered once, stored in `chats.memory_snapshot`, and sent
unchanged on every later turn, so that providers can keep reusing their cached
history. What a chat saves after that is already in its own tool calls.
"""

import logging
from dataclasses import dataclass

from db import ChatsRepository
from db.models import Chat, ChatMessage
from memory import MemoryProvider
from memory.block import NOTHING_SAVED

logger = logging.getLogger(__name__)

_RENDER_ATTEMPTS = 3


@dataclass(frozen=True)
class ChatMemory:
    """Memory as one chat uses it. A chat with memory off has none."""

    provider: MemoryProvider
    block: str


async def open_chat_memory(
    provider: MemoryProvider, chat_id: str, user_id: str, project_id: str | None
) -> ChatMemory:
    chats = ChatsRepository()
    for _ in range(_RENDER_ATTEMPTS):
        block = await chats.get_memory_snapshot(chat_id)
        if block is not None:
            return ChatMemory(provider=provider, block=block)
        claim = await chats.claim_memory_snapshot(chat_id, project_id)
        if claim is None:
            continue
        # An empty memory is stored too, or the block would appear, and break
        # the provider's cache, once this chat saves its first entry.
        block = await provider.build_block(user_id, project_id) or NOTHING_SAVED
        if await chats.store_memory_snapshot(chat_id, claim, block):
            return ChatMemory(provider=provider, block=block)
    # Memory or the chat's project kept changing, so the next turn renders it again.
    block = await provider.build_block(user_id, project_id) or NOTHING_SAVED
    return ChatMemory(provider=provider, block=block)


async def notify_turn_started(
    provider: MemoryProvider,
    chat: Chat,
    chat_messages: list[ChatMessage],
    memory_on: bool,
) -> None:
    """Tell the provider a turn starts. Its failure must not fail the turn."""
    try:
        if memory_on:
            # The first message of a scheduled run is the task's instructions, which
            # would otherwise be reviewed again on every run.
            is_instructions = (
                chat.scheduled_task_id is not None and len(chat_messages) == 1
            )
            await provider.on_turn_started(
                chat.user_id,
                chat.id,
                chat.project_id,
                None if is_instructions else _question_seq(chat_messages),
            )
        else:
            await provider.on_turn_without_memory(chat.user_id, chat.id)
    except Exception:
        logger.exception("Memory hook failed before a turn of chat %s", chat.id)


def _question_seq(chat_messages: list[ChatMessage]) -> int | None:
    """Of the message a person wrote that this turn answers. None if it resumes a turn.

    Tool results are stored as user messages too.
    """
    last = chat_messages[-1]
    if last.message["role"] != "user":
        return None
    content = last.message["content"]
    if isinstance(content, str) or any(
        block["type"] != "tool_result" for block in content
    ):
        return last.message_seq_num
    return None


async def notify_chat_finished(
    provider: MemoryProvider, user_id: str, chat_id: str, project_id: str | None
) -> None:
    """Tell the provider a turn is done. Its failure must not fail the turn."""
    try:
        await provider.on_chat_finished(user_id, chat_id, project_id)
    except Exception:
        logger.exception("Memory hook failed after a turn of chat %s", chat_id)
