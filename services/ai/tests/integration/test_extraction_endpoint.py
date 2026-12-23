"""POST /extract, with the Docling settings an admin stored in the database."""

import json
from collections.abc import AsyncIterator

import asyncpg
import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from db.configuration import ConfigurationRepository
from extraction import mime
from extraction.service import ExtractionService, ExtractionSettings
from routers import extraction_router
from state import AppState
from tests.extraction_documents import OCR_OFF, docx, xlsx

pytestmark = pytest.mark.integration

DOCLING_URL = "http://docling.test"
LETTER = docx("<w:p><w:r><w:t>Built-in text</w:t></w:r></w:p>")


async def _clear_docling_settings(db_pool: asyncpg.Pool) -> None:
    await db_pool.execute(
        "DELETE FROM configuration WHERE scope = 'global' AND key LIKE 'docling_%'"
    )


async def enable_docling(db_pool: asyncpg.Pool, preset: str) -> None:
    await db_pool.execute(
        "INSERT INTO configuration (scope, key, value) VALUES "
        "('global', 'docling_enabled', $1::jsonb), "
        "('global', 'docling_quality_preset', $2::jsonb)",
        json.dumps({"enabled": True}),
        json.dumps({"preset": preset}),
    )


@pytest.fixture
async def client(db_pool: asyncpg.Pool) -> AsyncIterator[AsyncClient]:
    await _clear_docling_settings(db_pool)
    app = FastAPI()
    app.state = AppState()  # type: ignore[assignment]
    service = ExtractionService(
        ExtractionSettings(concurrency=1, docling_url=DOCLING_URL, ocr=OCR_OFF),
        ConfigurationRepository(db_pool),
    )
    app.state.extraction_service = service
    app.include_router(extraction_router)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client
    finally:
        service.close()
        await _clear_docling_settings(db_pool)


async def post_file(
    client: AsyncClient,
    data: bytes,
    mime_type: str,
    filename: str | None,
    **fields: str,
) -> httpx.Response:
    form = {"mime_type": mime_type, **fields}
    if filename is not None:
        form["filename"] = filename
    return await client.post(
        "/extract",
        files={"file": ("upload", data, "application/octet-stream")},
        data=form,
    )


async def test_extract_reads_the_file_built_in_by_default(client: AsyncClient):
    response = await post_file(
        client, LETTER, "application/octet-stream", "letter.docx"
    )
    assert response.status_code == 200
    assert response.json() == {"text": "Built-in text"}


async def test_docling_reads_the_file_with_the_stored_preset(
    client: AsyncClient, db_pool: asyncpg.Pool
):
    await enable_docling(db_pool, "fast")
    with respx.mock(base_url=DOCLING_URL) as docling:
        convert = docling.post("/convert").mock(
            return_value=httpx.Response(200, json={"job_id": "job-1"})
        )
        docling.get("/jobs/job-1").mock(
            return_value=httpx.Response(
                200, json={"status": "completed", "markdown": "# Text"}
            )
        )
        response = await post_file(
            client, LETTER, "application/octet-stream", "letter.docx"
        )
    assert response.json() == {"text": "# Text"}
    assert convert.calls.last.request.url.params["preset"] == "fast"


async def test_overloaded_docling_answers_429_with_retry_after(
    client: AsyncClient, db_pool: asyncpg.Pool
):
    await enable_docling(db_pool, "balanced")
    with respx.mock(base_url=DOCLING_URL) as docling:
        docling.post("/convert").mock(
            return_value=httpx.Response(429, headers={"Retry-After": "45"})
        )
        response = await post_file(client, LETTER, mime.DOCX, None)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "45"


async def test_spreadsheet_rows_are_limited_by_the_caller(client: AsyncClient):
    rows = [["Name"], ["Rent"], ["Power"], ["Water"]]
    response = await post_file(
        client,
        xlsx(rows),
        "application/octet-stream",
        "costs.xlsx",
        max_spreadsheet_rows="3",
    )
    assert response.json() == {"text": "Sheet: Sheet1\nName\nRent"}


async def test_unreadable_file_answers_422(client: AsyncClient):
    response = await post_file(
        client, b"not a workbook", "application/octet-stream", "a.xlsx"
    )
    assert response.status_code == 422
    assert "XLSX" in response.json()["detail"]


async def test_request_without_mime_type_is_refused(client: AsyncClient):
    response = await client.post(
        "/extract", files={"file": ("upload", LETTER, "application/octet-stream")}
    )
    assert response.status_code == 422
