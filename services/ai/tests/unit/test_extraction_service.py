"""Docling routing, OCR cache and PDF failure texts of the extraction service."""

import shutil
import sys
from collections.abc import AsyncIterator, Callable, Iterator

import httpx
import pytest
import respx

from db.configuration import ConfigurationRepository
from db.models import DoclingQualityPreset, GlobalConfiguration
from extraction import mime
from extraction.docling import DoclingClient, DoclingFailed, DoclingOverloaded
from extraction.extractor import Extraction, ExtractionJob
from extraction.ocr import OcrSettings
from extraction.pool import ExtractionFailed, ExtractionInterrupted
from extraction.service import (
    ExtractionService,
    ExtractionSettings,
    _CacheKey,
    _TextCache,
    truncate_to_bytes,
)
from tests.extraction_documents import OCR_OFF, OCR_SETTINGS, docx, scanned_pdf, xlsx
from tools.document_handler import (
    PDF_EXTRACTION_FAILURE_REASON_PREFIX,
    PDF_EXTRACTION_FAILURE_TEXT,
)

DOCLING_URL = "http://docling.test"
LETTER = [
    "Dear parents, the excursion to the forest",
    "takes place next Friday morning at nine",
]

ServiceFactory = Callable[..., ExtractionService]


class StaticConfiguration(ConfigurationRepository):
    def __init__(self, configuration: GlobalConfiguration):
        super().__init__()
        self._configuration = configuration

    async def get_global_configuration(self) -> GlobalConfiguration:
        return self._configuration


@pytest.fixture
async def create_service() -> AsyncIterator[ServiceFactory]:
    services: list[ExtractionService] = []

    def create(
        *,
        docling_enabled: bool = False,
        docling_url: str | None = DOCLING_URL,
        ocr: OcrSettings = OCR_OFF,
    ) -> ExtractionService:
        configuration = GlobalConfiguration(
            docling_enabled=docling_enabled,
            docling_quality_preset=DoclingQualityPreset.QUALITY,
        )
        service = ExtractionService(
            ExtractionSettings(concurrency=1, docling_url=docling_url, ocr=ocr),
            StaticConfiguration(configuration),
        )
        services.append(service)
        return service

    yield create
    for service in services:
        service.close()


@pytest.fixture
def docling() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=DOCLING_URL, assert_all_called=False) as router:
        yield router


def converts_to(docling: respx.MockRouter, markdown: str) -> respx.Route:
    docling.get("/jobs/job-1").mock(
        return_value=httpx.Response(
            200, json={"status": "completed", "markdown": markdown}
        )
    )
    return docling.post("/convert").mock(
        return_value=httpx.Response(200, json={"job_id": "job-1"})
    )


LETTER_DOCX = docx("<w:p><w:r><w:t>Built-in text</w:t></w:r></w:p>")


async def test_files_are_read_built_in_when_docling_is_off(
    create_service: ServiceFactory, docling: respx.MockRouter
):
    convert = converts_to(docling, "# Docling text")
    text = await create_service().extract_text(
        LETTER_DOCX, mime.DOCX, "letter.docx", 1000
    )
    assert text == "Built-in text"
    assert not convert.called


async def test_docling_converts_the_formats_it_reads_when_on(
    create_service: ServiceFactory, docling: respx.MockRouter
):
    convert = converts_to(docling, "# Docling text")
    service = create_service(docling_enabled=True)
    text = await service.extract_text(
        LETTER_DOCX, "application/octet-stream", "letter.docx", 10
    )
    assert text == "# Docling text"
    request = convert.calls.last.request
    assert request.url.params["preset"] == "quality"
    assert b'filename="letter.docx"' in request.content

    email = b"From: a@example.com\r\nSubject: Hi\r\n\r\nBody"
    assert (await service.extract_text(email, mime.EML, None, 10)).endswith("Body")
    assert convert.call_count == 1


async def test_overloaded_docling_asks_to_retry_later(
    create_service: ServiceFactory, docling: respx.MockRouter
):
    docling.post("/convert").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "12"})
    )
    with pytest.raises(DoclingOverloaded) as raised:
        await create_service(docling_enabled=True).extract_text(
            LETTER_DOCX, mime.DOCX, None, 10
        )
    assert raised.value.retry_after_seconds == 12


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(503),
        httpx.Response(500, text="boom"),
        httpx.Response(200, json={"unexpected": True}),
    ],
)
async def test_failing_docling_falls_back_to_the_built_in_extraction(
    create_service: ServiceFactory, docling: respx.MockRouter, failure: httpx.Response
):
    docling.post("/convert").mock(return_value=failure)
    service = create_service(docling_enabled=True)
    assert (
        await service.extract_text(LETTER_DOCX, mime.DOCX, None, 10) == "Built-in text"
    )


async def test_failed_conversion_falls_back_to_the_built_in_extraction(
    create_service: ServiceFactory, docling: respx.MockRouter
):
    docling.post("/convert").mock(
        return_value=httpx.Response(200, json={"job_id": "job-1"})
    )
    docling.get("/jobs/job-1").mock(
        return_value=httpx.Response(
            200, json={"status": "failed", "detail": "Corrupt file"}
        )
    )
    service = create_service(docling_enabled=True)
    assert (
        await service.extract_text(LETTER_DOCX, mime.DOCX, None, 10) == "Built-in text"
    )


async def test_docling_without_url_falls_back_to_the_built_in_extraction(
    create_service: ServiceFactory,
):
    service = create_service(docling_enabled=True, docling_url=None)
    assert (
        await service.extract_text(LETTER_DOCX, mime.DOCX, None, 10) == "Built-in text"
    )


async def test_docling_client_polls_until_the_job_is_done(docling: respx.MockRouter):
    docling.post("/convert").mock(
        return_value=httpx.Response(200, json={"job_id": "job-1"})
    )
    docling.get("/jobs/job-1").mock(
        side_effect=[
            httpx.Response(200, json={"status": "pending"}),
            httpx.Response(200, json={"status": "running"}),
            httpx.Response(200, json={"status": "completed", "markdown": "Done"}),
        ]
    )
    client = DoclingClient(DOCLING_URL, poll_interval_seconds=0)
    assert await client.convert(b"data", "a.pdf", "fast") == "Done"


async def test_docling_client_gives_up_after_its_timeout(docling: respx.MockRouter):
    docling.post("/convert").mock(
        return_value=httpx.Response(200, json={"job_id": "job-1"})
    )
    docling.get("/jobs/job-1").mock(
        return_value=httpx.Response(200, json={"status": "running"})
    )
    client = DoclingClient(
        DOCLING_URL, poll_interval_seconds=0.01, timeout_seconds=0.05
    )
    with pytest.raises(DoclingFailed, match="timed out"):
        await client.convert(b"data", "a.pdf", "fast")


async def test_empty_file_has_no_text(create_service: ServiceFactory):
    assert await create_service().extract_text(b"", mime.PDF, "empty.pdf", 10) == ""


async def test_spreadsheets_keep_textual_cells_up_to_the_row_limit(
    create_service: ServiceFactory, docling: respx.MockRouter
):
    rows = [["Name", "Amount"], ["Rent", "1200"], ["Power", "80"], ["Water", "40"]]
    service = create_service()
    assert await service.extract_text(xlsx(rows), mime.XLSX, None, 3) == (
        "Sheet: Sheet1\nName\tAmount\nRent"
    )

    converts_to(
        docling, "| Name | Amount |\n| --- | --- |\n| Rent | 1200 |\n| Power | 80 |"
    )
    service = create_service(docling_enabled=True)
    assert await service.extract_text(xlsx(rows), mime.XLSX, "costs.xlsx", 2) == (
        "| Name | Amount |\n| Rent |"
    )


async def test_pdf_without_text_gets_a_marker(create_service: ServiceFactory):
    service = create_service()
    text = await service.extract_text(scanned_pdf(LETTER), mime.PDF, "scan.pdf", 10)
    assert text == PDF_EXTRACTION_FAILURE_TEXT


async def test_unreadable_pdf_gets_a_marker_with_the_reason(
    create_service: ServiceFactory,
):
    text = await create_service().extract_text(
        b"%PDF-1.4 broken", mime.PDF, "a.pdf", 10
    )
    assert text.startswith(PDF_EXTRACTION_FAILURE_REASON_PREFIX)
    assert "Failed to open PDF" in text
    assert text.endswith("]")


async def test_unreadable_files_of_other_formats_fail(create_service: ServiceFactory):
    with pytest.raises(ExtractionFailed):
        await create_service().extract_text(b"not a workbook", mime.XLSX, "a.xlsx", 10)


@pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="Tesseract is not installed"
)
async def test_ocr_results_are_cached(create_service: ServiceFactory):
    service = create_service(ocr=OCR_SETTINGS)
    jobs: list[ExtractionJob] = []
    run = service._pool.run

    async def counting_run(job: ExtractionJob) -> Extraction:
        jobs.append(job)
        return await run(job)

    service._pool.run = counting_run  # type: ignore[method-assign]
    scan = scanned_pdf(LETTER)
    first = await service.extract_text(scan, mime.PDF, "scan.pdf", 10)
    assert "excursion" in first
    assert await service.extract_text(scan, mime.PDF, "copy.pdf", 10) == first
    assert len(jobs) == 1


def test_text_cache_forgets_the_oldest_entries_first():
    text = "x" * 100
    cache = _TextCache(8 * sys.getsizeof(text))

    def key(number: int) -> _CacheKey:
        return _CacheKey(bytes([number]) * 32, mime.PDF, 10)

    for number in range(9):
        cache.put(key(number), text)
    assert cache.get(key(0)) is None
    assert cache.get(key(8)) == text
    cache.put(key(9), "y" * 10_000)
    assert cache.get(key(9)) is None, "entries over an eighth of the cache are not kept"


async def test_interrupted_extraction_is_retried_once_then_given_up(
    create_service: ServiceFactory,
):
    service = create_service()

    async def interrupted(job: ExtractionJob) -> Extraction:
        raise ExtractionInterrupted("The extraction worker stopped unexpectedly")

    service._pool.run = interrupted  # type: ignore[method-assign]
    with pytest.raises(ExtractionInterrupted):
        await service.extract_text(b"poison", "text/plain", "a.txt", 10)
    with pytest.raises(ExtractionFailed, match="stopped unexpectedly"):
        await service.extract_text(b"poison", "text/plain", "a.txt", 10)
    with pytest.raises(ExtractionInterrupted):
        await service.extract_text(b"poison pdf", mime.PDF, "a.pdf", 10)
    text = await service.extract_text(b"poison pdf", mime.PDF, "a.pdf", 10)
    assert text.startswith(PDF_EXTRACTION_FAILURE_REASON_PREFIX)


async def test_success_clears_interrupted_attempts(create_service: ServiceFactory):
    service = create_service()
    run = service._pool.run
    interrupt = True

    async def flaky(job: ExtractionJob) -> Extraction:
        if interrupt:
            raise ExtractionInterrupted("The extraction worker stopped unexpectedly")
        return await run(job)

    service._pool.run = flaky  # type: ignore[method-assign]
    with pytest.raises(ExtractionInterrupted):
        await service.extract_text(b"flaky", "text/plain", "a.txt", 10)
    interrupt = False
    assert await service.extract_text(b"flaky", "text/plain", "a.txt", 10) == "flaky"
    interrupt = True
    with pytest.raises(ExtractionInterrupted):
        await service.extract_text(b"flaky", "text/plain", "a.txt", 10)


async def test_text_is_cut_to_the_byte_limit(create_service: ServiceFactory):
    service = create_service()
    text = await service.extract_text(
        "ü".encode() * 1000, "text/plain", "a.txt", 10, max_text_bytes=500
    )
    assert len(text.encode()) <= 500
    assert text.endswith("exceeded the configured byte limit.]")
    assert text.startswith("üü")


def test_truncation_keeps_short_texts_and_whole_characters():
    assert truncate_to_bytes("short", 100) == "short"
    assert truncate_to_bytes("ü" * 10, 5) == "üü"
