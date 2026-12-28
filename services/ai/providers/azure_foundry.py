"""
Azure AI Foundry Provider.

Supports both Anthropic (Claude) and OpenAI (GPT) models deployed on Azure AI Foundry.
Auto-detects model family from model ID and delegates to the appropriate provider.
Authenticates with the resource's API key when one is configured, and otherwise
falls back to DefaultAzureCredential (Managed Identity on Azure VMs).

For OpenAI models, uses the v1 API (no dated api-version required):
  https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle
"""

import asyncio
import logging
from collections.abc import AsyncGenerator
from typing import Any, ClassVar

from anthropic import AsyncAnthropicFoundry
from anthropic import DefaultAsyncHttpxClient as AnthropicHttpxClient
from anthropic.types.message_stream_event import MessageStreamEvent
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AsyncOpenAI
from openai import DefaultAsyncHttpxClient as OpenAIHttpxClient

from outbound import outbound_client

from . import ContextWindowInfo, LLMProvider, TokenUsage
from .anthropic import AnthropicProvider
from .openai import OpenAIProvider
from .types import ProviderError, ProviderType

logger = logging.getLogger(__name__)

ANTHROPIC_TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"
OPENAI_TOKEN_SCOPE = "https://ai.azure.com/.default"


def _is_anthropic_model(model: str) -> bool:
    """Detect if a model ID refers to an Anthropic model."""
    lower = model.lower()
    return "claude" in lower or "anthropic" in lower


class AzureFoundryProvider(LLMProvider):
    """Provider for models deployed on Azure AI Foundry.

    Auto-detects whether to use the Anthropic or OpenAI SDK based on the model ID.
    Authenticates with ``api_key`` when given, otherwise via Azure Managed Identity
    (DefaultAzureCredential).
    """

    provider_type: ClassVar[ProviderType] = ProviderType.AZURE_FOUNDRY

    @property
    def supports_citations(self) -> bool:
        return self._delegate.supports_citations

    def __init__(self, endpoint_url: str, model: str, api_key: str | None = None):
        self.endpoint_url = endpoint_url.rstrip("/")
        self.model = model
        self.model_name = model

        if _is_anthropic_model(model):
            client = self._build_anthropic_client(api_key)
            self._delegate = AnthropicProvider(api_key="unused", model=model)
            self._delegate.client = client
        else:
            client = self._build_openai_client(api_key)
            self._delegate = OpenAIProvider(api_key="unused", model=model)
            self._delegate.client = client
            # Not verified against Azure's Responses API, so leave it out.
            self._delegate.sends_prompt_cache_key = False

        logger.info(
            f"Initialized AzureFoundryProvider for model '{model}' "
            f"(family={'anthropic' if _is_anthropic_model(model) else 'openai'}, "
            f"endpoint={self.endpoint_url})"
        )

    def _build_anthropic_client(self, api_key: str | None) -> AsyncAnthropicFoundry:
        base_url = f"{self.endpoint_url}/anthropic/"
        http_client = outbound_client(AnthropicHttpxClient)
        if api_key:
            return AsyncAnthropicFoundry(
                api_key=api_key, base_url=base_url, http_client=http_client
            )
        token_provider = get_bearer_token_provider(
            DefaultAzureCredential(), ANTHROPIC_TOKEN_SCOPE
        )
        return AsyncAnthropicFoundry(
            azure_ad_token_provider=token_provider,
            base_url=base_url,
            http_client=http_client,
        )

    def _build_openai_client(self, api_key: str | None) -> AsyncOpenAI:
        base_url = f"{self.endpoint_url}/openai/v1/"
        http_client = outbound_client(OpenAIHttpxClient)
        if api_key:
            return AsyncOpenAI(
                api_key=api_key, base_url=base_url, http_client=http_client
            )

        sync_token_provider = get_bearer_token_provider(
            DefaultAzureCredential(), OPENAI_TOKEN_SCOPE
        )

        async def _async_token_provider() -> str:
            return await asyncio.to_thread(sync_token_provider)

        return AsyncOpenAI(
            api_key=_async_token_provider, base_url=base_url, http_client=http_client
        )

    async def get_context_window_tokens(self) -> ContextWindowInfo:
        return await self._delegate.get_context_window_tokens()

    @property
    def requires_max_tokens(self) -> bool:
        return self._delegate.requires_max_tokens

    async def stream_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        messages: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
        *,
        model: str | None = None,
    ) -> AsyncGenerator[MessageStreamEvent, None]:
        try:
            async for event in self._delegate.stream_response(
                prompt=prompt,
                max_tokens=max_tokens,
                tools=tools,
                messages=messages,
                system_prompt=system_prompt,
                model=model,
            ):
                yield event
        except ProviderError as e:
            raise ProviderError(
                e.message,
                provider_type=self.provider_type,
                model=model or self.model_name,
                status_code=e.status_code,
                cause=e,
                is_context_overflow=e.is_context_overflow,
            ) from e

    async def generate_response(
        self,
        prompt: str,
        max_tokens: int | None = None,
        *,
        model: str | None = None,
        reasoning: bool = True,
    ) -> tuple[str, TokenUsage]:
        try:
            return await self._delegate.generate_response(
                prompt=prompt,
                max_tokens=max_tokens,
                model=model,
                reasoning=reasoning,
            )
        except ProviderError as e:
            raise ProviderError(
                e.message,
                provider_type=self.provider_type,
                model=model or self.model_name,
                status_code=e.status_code,
                cause=e,
                is_context_overflow=e.is_context_overflow,
            ) from e

    async def health_check(
        self,
        *,
        model: str | None = None,
    ) -> bool:
        return await self._delegate.health_check(model=model)
