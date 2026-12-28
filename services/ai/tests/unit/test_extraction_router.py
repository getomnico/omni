"""How POST /extract answers extraction outcomes, and its cancelling of work
whose client went away."""

import asyncio
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from extraction.pool import ExtractionBusy, ExtractionFailed, ExtractionInterrupted
from routers import extraction_router
from routers.extraction import ClientDisconnected, run_until_disconnected


class StubService:
    def __init__(self) -> None:
        self.error: Exception | None = None
        self.max_text_bytes: int | None = None

    async def extract_text(
        self, data, mime_type, filename, max_spreadsheet_rows, max_text_bytes=None
    ) -> str:
        self.max_text_bytes = max_text_bytes
        if self.error is not None:
            raise self.error
        return data.decode()


@pytest.fixture
def service() -> StubService:
    return StubService()


@pytest.fixture
async def client(service: StubService) -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    app.state.extraction_service = service
    app.include_router(extraction_router)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


async def post(client: AsyncClient, **form: str):
    return await client.post(
        "/extract",
        files={"file": ("upload", b"Hello")},
        data={"mime_type": "text/plain", **form},
    )


async def test_passes_the_text_limit_on(client: AsyncClient, service: StubService):
    response = await post(client, max_text_bytes="1024")
    assert response.status_code == 200
    assert response.json() == {"text": "Hello"}
    assert service.max_text_bytes == 1024


@pytest.mark.parametrize(
    ("error", "status", "retry_after"),
    [
        (ExtractionBusy("busy"), 429, None),
        (
            ExtractionInterrupted("The extraction worker stopped unexpectedly"),
            503,
            None,
        ),
        (ExtractionFailed("Failed to open PDF"), 422, None),
    ],
)
async def test_maps_failures_to_status_codes(
    client: AsyncClient,
    service: StubService,
    error: Exception,
    status: int,
    retry_after: str | None,
):
    service.error = error
    response = await post(client)
    assert response.status_code == status
    assert response.headers.get("retry-after") == retry_after


class DisconnectingRequest:
    def __init__(self) -> None:
        self.polls = 0

    async def is_disconnected(self) -> bool:
        self.polls += 1
        return self.polls >= 2


async def test_work_is_cancelled_when_the_client_goes_away(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("routers.extraction._DISCONNECT_POLL_SECONDS", 0.01)
    cancelled = asyncio.Event()

    async def work() -> str:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return "never"

    with pytest.raises(ClientDisconnected):
        await run_until_disconnected(DisconnectingRequest(), work())  # type: ignore[arg-type]
    assert cancelled.is_set()


async def test_finished_work_returns_its_result():
    async def work() -> str:
        return "done"

    assert await run_until_disconnected(DisconnectingRequest(), work()) == "done"  # type: ignore[arg-type]
