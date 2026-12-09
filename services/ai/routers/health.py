"""Health check endpoint."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from config import PORT
from state import AppState

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    service: str
    port: int
    embedding_provider: str | None
    embedding_model: str | None


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> HealthResponse:
    """Liveness check, also used by container probes.

    A fresh install has no embedding provider until an admin sets one up, so
    that state is reported as nulls rather than as a failure. The check reads
    in-memory state only, so a database blip doesn't get the pod restarted.
    """
    app_state: AppState = request.app.state
    provider = app_state.embedding_provider

    return HealthResponse(
        status="healthy",
        service="ai",
        port=PORT,
        embedding_provider=app_state.embedding_provider_type,
        embedding_model=provider.get_model_name() if provider else None,
    )
