"""Decides whether a change may run without asking the person first."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from anthropic.types import ToolUseBlockParam

from approvals.checks import (
    CHECK_FAILED_REASON,
    MAX_INPUT_CHARS,
    MAX_REASON_CHARS,
    NOT_ASKED_REASON,
    TOO_LONG_REASON,
    CheckResponseError,
    memory_prompt,
    parse_memory_answers,
    parse_risk_answers,
    parse_same_kind,
    reason_to_ask,
    reason_to_ask_about_memory,
    risk_prompt,
    same_kind_prompt,
    was_asked_for,
)
from db.chats import ChatsRepository
from db.configuration import ConfigurationRepository
from datetime_utils import format_datetime
from db.messages import MessagesRepository
from db.models import AllowedAction, ApprovalMode, ChatMessage, UserConfiguration
from db.tool_approvals import ApprovalSource
from extensions import UsageDeniedError, enforce_usage_gates
from provider_cache import ResolvedModel
from providers import ProviderError
from services.usage import UsageContext, UsagePurpose, track_usage
from tools.registry import NewMemory, ToolCallSource, ToolContext, ToolRegistry

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_SECONDS = 20.0
# Some models reason before they answer even when asked not to.
CHECK_MAX_TOKENS = 2000

ALWAYS_ALLOWED_REASON = "You always allow actions like this."
SHARED_ACCOUNT_REASON = "it uses the workspace's shared account"
NEW_KIND_REASON = "it isn't like the actions you always allow"


@dataclass(frozen=True)
class ApprovalDecision:
    # None when the person has to decide.
    approved_by: ApprovalSource | None
    reason: str | None


_ASK = ApprovalDecision(approved_by=None, reason=None)


def _ask(reason: str) -> ApprovalDecision:
    return ApprovalDecision(approved_by=None, reason=reason)


def can_skip_approval(source: ToolCallSource | None) -> bool:
    """Whether the person can always allow this kind of call.

    Only actions that run on the person's own account in a connected source
    can. Of Omni's own tools that ask, only a new memory ever runs without
    asking, in auto-approve mode. Changes made with the workspace's shared
    account always ask.
    """
    return source is not None and not source.uses_shared_account


class ApprovalReviewer:
    """Reviews the calls of one chat, including those of its sub-agents.

    The mode, the workspace setting and the always-allowed actions are read for
    each batch of calls, so changing any of them works in the middle of a run.
    """

    def __init__(
        self,
        *,
        chat_id: str,
        user_id: str,
        resolve_model: Callable[[], Awaitable[ResolvedModel | None]],
    ) -> None:
        self._chat_id = chat_id
        self._user_id = user_id
        self._resolve_model = resolve_model

    async def review(
        self,
        tool_calls: list[ToolUseBlockParam],
        registry: ToolRegistry,
        context: ToolContext,
    ) -> dict[str, ApprovalDecision]:
        """Decisions by tool call id. Never raises: a failed check asks."""
        try:
            return await self._review(tool_calls, registry, context)
        except Exception:
            logger.exception("Approval review failed for chat %s", self._chat_id)
            return {tool_call["id"]: _ASK for tool_call in tool_calls}

    async def _review(
        self,
        tool_calls: list[ToolUseBlockParam],
        registry: ToolRegistry,
        context: ToolContext,
    ) -> dict[str, ApprovalDecision]:
        configuration = ConfigurationRepository()
        settings = await configuration.get_global_configuration()
        if not settings.skip_approvals_enabled:
            return {tool_call["id"]: _ASK for tool_call in tool_calls}
        mode = await ChatsRepository().get_approval_mode(self._chat_id)
        allowed = await configuration.get_always_allowed_actions(self._user_id)
        messages = (
            typed_messages(await MessagesRepository().get_active_path(self._chat_id))
            if mode is ApprovalMode.AUTO or allowed
            else []
        )

        async def decide(tool_call: ToolUseBlockParam) -> ApprovalDecision:
            if mode is ApprovalMode.AUTO:
                memory = await registry.new_memory(
                    tool_call["name"], tool_call["input"], context
                )
                if memory is not None:
                    return await self._decide_memory(
                        memory, messages, context.user_configuration
                    )
            return await self._decide(
                tool_call,
                registry.tool_call_source(tool_call["name"]),
                mode,
                allowed,
                messages,
            )

        decisions = await asyncio.gather(*(decide(call) for call in tool_calls))
        return {
            tool_call["id"]: decision
            for tool_call, decision in zip(tool_calls, decisions, strict=True)
        }

    async def _decide(
        self,
        tool_call: ToolUseBlockParam,
        source: ToolCallSource | None,
        mode: ApprovalMode,
        allowed: list[AllowedAction],
        messages: list[str],
    ) -> ApprovalDecision:
        auto = mode is ApprovalMode.AUTO
        if source is None:
            return _ASK
        if source.uses_shared_account:
            return _ask(SHARED_ACCOUNT_REASON) if auto else _ASK
        examples = [
            entry.example
            for entry in allowed
            if entry.source_id == source.source_id
            and entry.action_name == source.action_name
        ]
        if not examples and not auto:
            return _ASK
        tool_input = tool_call["input"]
        if len(json.dumps(tool_input, ensure_ascii=False)) > MAX_INPUT_CHARS:
            return _ask(TOO_LONG_REASON)

        try:
            same_kind = bool(examples) and await self._is_same_kind(
                source, tool_input, examples
            )
            if not same_kind and not auto:
                return _ask(NEW_KIND_REASON)
            answers = parse_risk_answers(
                await self._ask_model(
                    risk_prompt(
                        messages=messages,
                        app=source.source_name,
                        action=source.action_name,
                        description=source.description,
                        tool_input=tool_input,
                    )
                )
            )
        except (
            CheckResponseError,
            ProviderError,
            TimeoutError,
            UsageDeniedError,
        ) as error:
            logger.warning(
                "Approval check failed for %s in chat %s: %s",
                tool_call["name"],
                self._chat_id,
                error,
            )
            return _ask(CHECK_FAILED_REASON)

        if same_kind:
            # The person allowed this kind of action, whatever its risks, for when they ask
            # for it. Text the assistant read could ask for it too.
            runs = answers.only_reads or was_asked_for(answers)
            ask_reason = None if runs else NOT_ASKED_REASON
        else:
            ask_reason = reason_to_ask(answers)
        logger.info(
            "Approval check of %s in chat %s: %s (%s)",
            tool_call["name"],
            self._chat_id,
            "asks" if ask_reason else "approved",
            answers.model_dump_json(exclude={"reason"}),
        )
        if ask_reason is not None:
            return _ask(ask_reason)
        if same_kind:
            return ApprovalDecision(
                approved_by=ApprovalSource.ALWAYS_ALLOWED,
                reason=ALWAYS_ALLOWED_REASON,
            )
        return ApprovalDecision(
            approved_by=ApprovalSource.MODEL_CHECK,
            reason=answers.reason[:MAX_REASON_CHARS],
        )

    async def _decide_memory(
        self,
        memory: NewMemory,
        messages: list[str],
        user_configuration: UserConfiguration | None,
    ) -> ApprovalDecision:
        """Whether the user asked to have exactly this remembered."""
        entry = {
            "subject": memory.subject,
            "content": memory.content,
            "kind": memory.kind.value,
            "expires_at": memory.expires_at,
        }
        if len(json.dumps(entry, ensure_ascii=False)) > MAX_INPUT_CHARS:
            return _ask(TOO_LONG_REASON)
        try:
            answers = parse_memory_answers(
                await self._ask_model(
                    memory_prompt(
                        messages=messages,
                        entry=entry,
                        today=format_datetime(
                            datetime.now(UTC), user_configuration, "%A, %B %d, %Y"
                        ),
                    )
                )
            )
        except (
            CheckResponseError,
            ProviderError,
            TimeoutError,
            UsageDeniedError,
        ) as error:
            logger.warning("Memory check failed in chat %s: %s", self._chat_id, error)
            return _ask(CHECK_FAILED_REASON)

        ask_reason = reason_to_ask_about_memory(answers)
        logger.info(
            "Memory check in chat %s: %s (%s)",
            self._chat_id,
            "asks" if ask_reason else "approved",
            answers.model_dump_json(),
        )
        if ask_reason is not None:
            return _ask(ask_reason)
        return ApprovalDecision(approved_by=ApprovalSource.MODEL_CHECK, reason=None)

    async def _is_same_kind(
        self,
        source: ToolCallSource,
        tool_input: dict[str, object],
        examples: list[dict[str, object]],
    ) -> bool:
        return parse_same_kind(
            await self._ask_model(
                same_kind_prompt(
                    examples=examples,
                    app=source.source_name,
                    action=source.action_name,
                    description=source.description,
                    tool_input=tool_input,
                )
            )
        )

    async def _ask_model(self, prompt: str) -> str:
        model = await self._resolve_model()
        if model is None:
            raise CheckResponseError("No model is set up for the approval check")
        usage_context = UsageContext(
            user_id=self._user_id,
            model_id=model.model_record_id,
            model_name=model.model_name,
            provider_type=model.provider.provider_type,
            purpose=UsagePurpose.APPROVAL_CHECK,
            chat_id=self._chat_id,
        )
        await enforce_usage_gates(usage_context)
        started = time.monotonic()
        text, usage = await asyncio.wait_for(
            model.provider.generate_response(
                prompt=prompt,
                max_tokens=CHECK_MAX_TOKENS,
                model=model.model_name,
                reasoning=False,
            ),
            timeout=CHECK_TIMEOUT_SECONDS,
        )
        track_usage(
            usage_context,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_creation_tokens=usage.cache_creation_tokens,
            latency_ms=round((time.monotonic() - started) * 1000),
        )
        return text


def typed_messages(path: list[ChatMessage]) -> list[str]:
    """What the person typed, without attachments, tool results or replies."""
    typed: list[str] = []
    for row in path:
        if row.message["role"] != "user":
            continue
        content = row.message["content"]
        if isinstance(content, str):
            text = content
        else:
            text = "\n".join(
                block["text"] for block in content if block["type"] == "text"
            )
        if text.strip():
            typed.append(text)
    return typed
