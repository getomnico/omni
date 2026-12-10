"""Prompt endpoints."""

import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from extensions import UsageDeniedError, enforce_usage_gates
from schemas import PromptRequest, PromptResponse
from providers import LLMProvider
from provider_cache import ResolvedModel
from services.usage import UsageContext, UsageTracker, track_usage

logger = logging.getLogger(__name__)
router = APIRouter(tags=["prompts"])


async def _get_default_llm_provider(request: Request) -> ResolvedModel | None:
    """Return the default LLM provider from the database."""
    cache = getattr(request.app.state, "provider_cache", None)
    if cache is None:
        return None
    return await cache.resolve_default()


async def _get_secondary_llm_provider(request: Request) -> ResolvedModel | None:
    """Return the secondary (lightweight) LLM provider, falling back to default."""
    cache = getattr(request.app.state, "provider_cache", None)
    if cache is None:
        return None
    return await cache.resolve_secondary_or_default()


async def _enforce_prompt_usage_gates(
    resolved: ResolvedModel, body: PromptRequest
) -> UsageContext:
    """Run the usage gates and return the context to record the call under."""
    usage_ctx = UsageContext(
        user_id=body.user_id,
        model_id=resolved.model_record_id,
        model_name=resolved.model_name,
        provider_type=resolved.provider.provider_type,
        purpose=body.purpose,
    )
    try:
        await enforce_usage_gates(usage_ctx)
    except UsageDeniedError as e:
        raise HTTPException(status_code=429, detail=e.decision.reason) from e
    return usage_ctx


@router.post("/prompt")
async def generate_response(request: Request, body: PromptRequest):
    """Generate a response from the configured LLM provider with streaming support."""
    resolved = await _get_default_llm_provider(request)
    if not resolved:
        raise HTTPException(status_code=500, detail="LLM provider not initialized")
    llm_provider = resolved.provider
    logger.info(
        f"Generating response for prompt: {body.prompt[:50]}... (stream={body.stream})"
    )

    if not body.stream:
        # Non-streaming response (keep for backward compatibility)
        return await _generate_non_streaming_response(request, body)

    tracker = UsageTracker(await _enforce_prompt_usage_gates(resolved, body))

    # Streaming response
    async def stream_generator():
        try:
            stream = llm_provider.stream_response(
                body.prompt,
                max_tokens=body.max_tokens,
                model=resolved.model_name,
            )
            async for event in tracker.wrap_stream(stream):
                # Extract text content from MessageStreamEvent
                if event.type == "content_block_delta":
                    if event.delta.text:
                        yield event.delta.text
        except Exception as e:
            logger.error(f"Failed to generate streaming response: {str(e)}")
            return
        finally:
            # Tokens are billed even if the stream fails or the caller disconnects.
            tracker.save()

    return StreamingResponse(
        stream_generator(),
        media_type="text/plain",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def _generate_non_streaming_response(
    request: Request, body: PromptRequest
) -> PromptResponse:
    """Generate non-streaming response using the secondary (lightweight) model."""
    resolved = await _get_secondary_llm_provider(request)
    if not resolved:
        raise HTTPException(status_code=500, detail="LLM provider not initialized")
    llm_provider = resolved.provider
    usage_ctx = await _enforce_prompt_usage_gates(resolved, body)
    try:
        started_at = time.monotonic()
        generated_text, usage = await llm_provider.generate_response(
            body.prompt,
            max_tokens=body.max_tokens,
            model=resolved.model_name,
        )
        track_usage(
            usage_ctx,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_creation_tokens=usage.cache_creation_tokens,
            latency_ms=round((time.monotonic() - started_at) * 1000),
        )

        logger.info(f"Successfully generated response of length: {len(generated_text)}")
        return PromptResponse(response=generated_text)

    except Exception as e:
        logger.error(f"Failed to generate response: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Failed to generate response: {str(e)}"
        )
