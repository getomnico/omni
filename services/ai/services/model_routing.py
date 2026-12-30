"""Pick the model of an Auto chat from its first message, once."""

from __future__ import annotations

import asyncio
import logging
from typing import cast

from anthropic.types import ContentBlockParam

from attachments import (
    IMAGE_MEDIA_TYPES,
    as_omni_mention,
    as_omni_upload,
    is_textual_content_type,
)
from config import CONNECTOR_MANAGER_URL
from db import ChatsRepository
from db.model_providers import ModelsRepository
from db.models import Chat, ChatMessage, filter_sources_for_user
from db.uploads import UploadsRepository
from extensions import UsageDeniedError, enforce_usage_gates, extension_router
from message_types import as_omni_quote
from prompts import SOURCE_DISPLAY_NAMES
from provider_cache import ProviderCache
from provider_health import ProviderHealth, provider_health, wait_for_probes
from providers import TokenUsage
from routing import (
    AttachmentSummary,
    FallbackReason,
    ModelRouter,
    RoutingDecision,
    RoutingInput,
    TierList,
    load_tier_list,
)
from routing.classifier import ClassifierRouter
from routing.engine import RouteResult, route
from routing.selection import RoutableModel
from routing.types import MESSAGE_CHAR_LIMIT
from services.usage import UsageContext, UsagePurpose, track_usage
from tools.connector_handler import fetch_active_sources_from_connector_manager

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 4
# Roughly what providers charge for an image that fits their size limits.
IMAGE_TOKENS = 1_600
# Binary documents such as PDFs hold less text per byte than plain text.
BINARY_BYTES_PER_TOKEN = 10
# Routing runs before the first token, so the classifier goes without the
# app list rather than wait on a slow connector manager.
CONNECTED_APPS_TIMEOUT_SECONDS = 0.5

# Shadow routing runs off the request path; keep its tasks alive until done.
_shadow_tasks: set[asyncio.Task[None]] = set()


class NothingToRouteError(Exception):
    """The chat has no user message to route on."""


class NoModelConfiguredError(Exception):
    pass


async def load_routable_models(
    provider_cache: ProviderCache, tier_list: TierList
) -> list[RoutableModel]:
    """Rated models that can be used right now. Unrated models are never picked."""
    models: list[RoutableModel] = []
    for record in await ModelsRepository().list_active():
        tier = tier_list.tier_for(record.model_id, record.display_name, record.tier)
        if tier is None:
            continue
        resolved = await provider_cache.resolve_for_model(record.id)
        if resolved is None:
            continue
        entry = tier_list.match(record.model_id, record.display_name)
        context_tokens = (
            entry.context_tokens
            if entry is not None and entry.context_tokens != "unknown"
            else None
        )
        models.append(
            RoutableModel(
                record_id=record.id,
                provider_id=record.model_provider_id,
                display_name=record.display_name,
                tier=tier,
                score=entry.score if entry is not None else 0,
                supports_vision=resolved.supports_vision,
                context_tokens=context_tokens,
                is_default=record.is_default,
            )
        )
    return models


async def filter_available_models(
    provider_cache: ProviderCache,
    models: list[RoutableModel],
    health: ProviderHealth = provider_health,
) -> tuple[list[RoutableModel], list[FallbackReason]]:
    """Drop models whose provider is down. Stale results are refreshed in the background.

    When every provider is down the full list is returned: the chat fails
    either way, and its error then names the real problem.
    """

    async def check(model: RoutableModel) -> bool:
        resolved = await provider_cache.resolve_for_model(model.record_id)
        if resolved is None:
            return False
        return await resolved.provider.health_check(model=resolved.model_name)

    unknown: list[asyncio.Task[None]] = []
    seen: set[str] = set()
    for model in models:
        if model.provider_id in seen or not health.is_stale(model.provider_id):
            continue
        seen.add(model.provider_id)
        task = health.start_probe(model.provider_id, lambda m=model: check(m))
        if health.status(model.provider_id) is None:
            unknown.append(task)
    await wait_for_probes(unknown)

    available = [m for m in models if health.status(m.provider_id) is not False]
    if models and not available:
        logger.warning("No model provider is answering; routing without health info")
        return models, [FallbackReason.ALL_PROVIDERS_DOWN]
    if len(available) < len(models):
        logger.info(
            "Auto routing skips %d model(s) from providers that are down",
            len(models) - len(available),
        )
    return available, []


async def load_connected_apps(user_id: str) -> tuple[str, ...] | None:
    try:
        sources = await fetch_active_sources_from_connector_manager(
            CONNECTOR_MANAGER_URL, timeout=CONNECTED_APPS_TIMEOUT_SECONDS
        )
    except Exception:
        logger.warning("Could not load connected apps for routing", exc_info=True)
        return None
    return tuple(
        sorted(
            {
                SOURCE_DISPLAY_NAMES.get(s.source_type, s.source_type)
                for s in filter_sources_for_user(sources, user_id)
                if s.is_active and not s.is_deleted
            }
        )
    )


async def build_routing_input(
    chat: Chat, message: ChatMessage, connected_apps: tuple[str, ...] | None
) -> RoutingInput:
    content = message.message["content"]
    blocks = (
        [cast(ContentBlockParam, {"type": "text", "text": content})]
        if isinstance(content, str)
        else cast(list[ContentBlockParam], content)
    )

    texts: list[str] = []
    attachments: list[AttachmentSummary] = []
    mentions = 0
    quoted_chars = 0
    uploads_repo = UploadsRepository()
    for block in blocks:
        if block["type"] == "text":
            texts.append(block["text"])
        elif (upload_block := as_omni_upload(block)) is not None:
            upload = await uploads_repo.get(upload_block["source"]["upload_id"])
            if upload is None or upload.user_id != chat.user_id:
                continue
            is_image = upload.content_type in IMAGE_MEDIA_TYPES
            if is_image:
                tokens = IMAGE_TOKENS
            elif is_textual_content_type(upload.content_type):
                tokens = upload.size_bytes // CHARS_PER_TOKEN
            else:
                tokens = upload.size_bytes // BINARY_BYTES_PER_TOKEN
            attachments.append(
                AttachmentSummary(
                    content_type=upload.content_type,
                    approx_tokens=tokens,
                    is_image=is_image,
                )
            )
        elif as_omni_mention(block) is not None:
            mentions += 1
        elif (quote_block := as_omni_quote(block)) is not None:
            quoted_chars += len(quote_block["source"]["text"])

    text = "\n".join(texts)
    return RoutingInput(
        message=text[:MESSAGE_CHAR_LIMIT],
        message_tokens=(len(text) + quoted_chars) // CHARS_PER_TOKEN,
        attachments=tuple(attachments),
        mentioned_documents=mentions,
        in_project=chat.project_id is not None,
        connected_apps=connected_apps,
    )


async def _core_router(
    provider_cache: ProviderCache, chat: Chat
) -> tuple[ModelRouter | None, list[FallbackReason]]:
    plugged_in = extension_router()
    if plugged_in is not None:
        return plugged_in, []

    secondary = await provider_cache.resolve_secondary_or_default()
    if secondary is None:
        return None, [FallbackReason.NO_SECONDARY_MODEL]

    usage_ctx = UsageContext(
        user_id=chat.user_id,
        model_id=secondary.model_record_id,
        model_name=secondary.model_name,
        provider_type=secondary.provider.provider_type,
        purpose=UsagePurpose.MODEL_ROUTING,
        chat_id=chat.id,
    )
    try:
        await enforce_usage_gates(usage_ctx)
    except UsageDeniedError:
        return None, [FallbackReason.USAGE_DENIED]

    def on_usage(usage: TokenUsage, latency_ms: int) -> None:
        track_usage(
            usage_ctx,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_creation_tokens=usage.cache_creation_tokens,
            latency_ms=latency_ms,
        )

    return (
        ClassifierRouter(secondary.provider, secondary.model_name, on_usage),
        [],
    )


async def _route_first_message(
    provider_cache: ProviderCache, chat: Chat, message: ChatMessage
) -> RouteResult:
    tier_list = load_tier_list()
    connected_apps, rated_models = await asyncio.gather(
        load_connected_apps(chat.user_id),
        load_routable_models(provider_cache, tier_list),
    )
    models, health_fallbacks = await filter_available_models(
        provider_cache, rated_models
    )
    routing_input = await build_routing_input(chat, message, connected_apps)
    router, fallbacks = await _core_router(provider_cache, chat)
    fallbacks = [*health_fallbacks, *fallbacks]
    return await route(routing_input, models, router, fallbacks)


async def route_chat(
    provider_cache: ProviderCache, chat: Chat, chat_messages: list[ChatMessage]
) -> Chat | None:
    """Give a chat created without a model its model, and return the chat as stored."""
    first_user_message = next(
        (m for m in chat_messages if m.message["role"] == "user"), None
    )
    if first_user_message is None:
        raise NothingToRouteError(chat.id)

    result = await _route_first_message(provider_cache, chat, first_user_message)
    tier_list = load_tier_list()
    if result.model is not None:
        model_id = result.model.record_id
        model_tier = result.model.tier
    else:
        default = await ModelsRepository().get_default()
        if default is None:
            raise NoModelConfiguredError(chat.id)
        model_id = default.id
        model_tier = tier_list.tier_for(
            default.model_id, default.display_name, default.tier
        )

    decision = RoutingDecision(
        tier=result.tier,
        flags=result.decision.flags,
        router=result.router,
        fallbacks=result.fallbacks,
        latency_ms=result.latency_ms,
        model_id=model_id,
        model_tier=model_tier,
        tier_list_version=tier_list.version,
    )
    chats_repo = ChatsRepository()
    if await chats_repo.set_routed_model(chat.id, model_id):
        logger.info("Routed chat %s: %s", chat.id, decision.model_dump_json())
    else:
        logger.info("Chat %s was routed by another request", chat.id)

    return await chats_repo.get(chat.id)


def start_shadow_routing(
    provider_cache: ProviderCache, chat: Chat, first_message: ChatMessage
) -> None:
    """Route a manual chat in the background and log what Auto would have picked."""

    async def run() -> None:
        try:
            result = await _route_first_message(provider_cache, chat, first_message)
            logger.info(
                "Shadow routing for chat %s: tier=%s router=%s model=%s "
                "chosen_model=%s flags=%s fallbacks=%s latency_ms=%s",
                chat.id,
                result.tier,
                result.router,
                result.model.record_id if result.model else None,
                chat.model_id,
                result.decision.flags,
                [f.value for f in result.fallbacks],
                result.latency_ms,
            )
        except Exception:
            logger.warning("Shadow routing failed for chat %s", chat.id, exc_info=True)

    task = asyncio.create_task(run())
    _shadow_tasks.add(task)
    task.add_done_callback(_shadow_tasks.discard)
