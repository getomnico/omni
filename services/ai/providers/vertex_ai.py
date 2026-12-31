"""
Google Cloud Vertex AI Provider.

Supports both Anthropic (Claude) and Gemini models on Vertex AI.
Auto-detects model family from model ID and delegates to the appropriate provider.
Uses Application Default Credentials (ADC) for authentication — no API key needed.
"""

import logging
from collections.abc import AsyncGenerator
from typing import Any, ClassVar

from anthropic import AsyncAnthropicVertex
from anthropic.types.message_stream_event import MessageStreamEvent
from google import genai

from outbound import checked_region
from . import ContextWindowInfo, LLMProvider, TokenUsage
from .anthropic import AnthropicProvider
from .gemini import GeminiProvider
from .types import ProviderError, ProviderType

logger = logging.getLogger(__name__)


def _is_claude_model(model: str) -> bool:
    """Detect if a model ID refers to an Anthropic model."""
    lower = model.lower()
    return "claude" in lower or "anthropic" in lower


class VertexAIProvider(LLMProvider):
    """Provider for models on Google Cloud Vertex AI.

    Auto-detects whether to use the Anthropic or Gemini SDK based on the model ID,
    and authenticates via Application Default Credentials (ADC).
    """

    provider_type: ClassVar[ProviderType] = ProviderType.VERTEX_AI

    @property
    def supports_citations(self) -> bool:
        return self._delegate.supports_citations

    def __init__(self, region: str, project_id: str, model: str):
        self.region = checked_region(region)
        self.project_id = project_id
        self.model = model
        self.model_name = model

        if _is_claude_model(model):
            client = AsyncAnthropicVertex(region=region, project_id=project_id)
            self._delegate = AnthropicProvider(api_key="unused", model=model)
            self._delegate.client = client
        else:
            client = genai.Client(vertexai=True, project=project_id, location=region)
            self._delegate = GeminiProvider(api_key="unused", model=model)
            self._delegate.client = client

        logger.info(
            f"Initialized VertexAIProvider for model '{model}' "
            f"(family={'anthropic' if _is_claude_model(model) else 'gemini'}, "
            f"region={region}, project={project_id})"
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
