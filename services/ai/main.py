"""Omni AI Service - Entry Point"""

import asyncio
import logging
import os

import uvicorn
from fastapi import FastAPI

from callers import ALLOWED_PATHS, RequireCaller, caller_headers, secret_from_env
from config import PORT
from db import ConfigurationRepository
from extensions import start_extensions, stop_extensions
from extraction.service import ExtractionService, extraction_settings
from logger import setup_logging
from outbound import RefuseOutbound
from routers import (
    agents_router,
    chat_router,
    embeddings_router,
    extraction_router,
    health_router,
    internal_router,
    memory_router,
    model_providers_router,
    prompts_router,
    provider_catalog_router,
    scheduled_tasks_router,
    uploads_router,
    usage_router,
)
from scheduled_tasks.worker import run_scheduled_tasks
from services import (
    EmbeddingQueueService,
    initialize_providers,
    shutdown_providers,
    start_batch_processor,
)
from services.memory_review import run_memory_reviews
from services.memory_sweep import run_memory_sweep
from services.usage_rollup import run_usage_rollup
from state import AppState
from telemetry import init_telemetry

setup_logging()
logger = logging.getLogger(__name__)

app = FastAPI(title="Omni AI Service", version="0.1.0")

app.state = AppState()  # type: ignore[assignment]

init_telemetry(app, "omni-ai")
# Fails here if this service's own secret is missing, instead of on the first tool call.
caller_headers()
app.add_middleware(
    RequireCaller,
    secrets={service: secret_from_env(service) for service in ALLOWED_PATHS},
)
app.add_middleware(RefuseOutbound)

# Include routers
app.include_router(health_router)
app.include_router(embeddings_router)
app.include_router(extraction_router)
app.include_router(prompts_router)
app.include_router(chat_router)
app.include_router(model_providers_router)
app.include_router(agents_router)
app.include_router(uploads_router)
app.include_router(usage_router)
app.include_router(internal_router)
app.include_router(memory_router)
app.include_router(provider_catalog_router)
app.include_router(scheduled_tasks_router)


@app.on_event("startup")
async def startup_event():
    """Initialize services on startup."""
    try:
        app.state.embedding_queue = EmbeddingQueueService(app.state)
        await app.state.embedding_queue.start()
        await initialize_providers(app.state)
        await start_extensions(app.state)
        await start_batch_processor(app.state)
        app.state.extraction_service = ExtractionService(
            extraction_settings(), ConfigurationRepository()
        )
        asyncio.create_task(run_usage_rollup())
        asyncio.create_task(run_memory_sweep(app.state.memory_provider))
        asyncio.create_task(
            run_memory_reviews(app.state.memory_provider, app.state.provider_cache)
        )

        asyncio.create_task(run_scheduled_tasks(app.state))

        if os.getenv("AGENTS_ENABLED", "false").lower() == "true":
            from agents.queue_worker import run_agent_queue_worker
            from agents.scheduler import run_agent_schedule_materializer

            asyncio.create_task(run_agent_schedule_materializer(app.state))
            asyncio.create_task(run_agent_queue_worker(app.state))
    except Exception as e:
        logger.error(f"Failed to initialize services: {e}")
        raise e


@app.on_event("shutdown")
async def shutdown_event():
    """Cleanup on shutdown."""
    if hasattr(app.state, "embedding_queue"):
        await app.state.embedding_queue.stop()
    await shutdown_providers(app.state)
    await stop_extensions(app.state)
    if app.state.extraction_service is not None:
        app.state.extraction_service.close()


if __name__ == "__main__":
    logger.info(f"Starting AI service on port {PORT}")

    uvicorn.run(app, host="0.0.0.0", port=PORT)
