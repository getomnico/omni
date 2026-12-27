"""Text of a file for the index: Docling when an admin turned it on and it can
read the format, else the built-in extraction in the worker pool."""

import hashlib
import logging
import sys
from collections import OrderedDict
from dataclasses import dataclass

import config
from db.configuration import ConfigurationRepository
from tools.document_handler import (
    PDF_EXTRACTION_FAILURE_REASON_PREFIX,
    PDF_EXTRACTION_FAILURE_TEXT,
)

from . import mime
from .docling import DoclingClient, DoclingFailed
from .extractor import ExtractionJob
from .ocr import OcrSettings
from .pool import ExtractionFailed, ExtractionPool
from .spreadsheet import filter_spreadsheet_text

logger = logging.getLogger(__name__)

# The OCR budget covers Tesseract only; parsing and rendering come on top.
_POOL_TIMEOUT_MARGIN_SECONDS = 300
_OCR_CACHE_MAX_BYTES = 32 * 1024 * 1024
_DEFAULT_DOCLING_FILENAME = "document"


@dataclass(frozen=True)
class ExtractionSettings:
    concurrency: int
    docling_url: str | None
    ocr: OcrSettings


def extraction_settings() -> ExtractionSettings:
    return ExtractionSettings(
        concurrency=config.EXTRACTION_CONCURRENCY,
        docling_url=config.DOCLING_URL,
        ocr=OcrSettings(
            enabled=config.OCR_ENABLED,
            languages=config.OCR_LANGUAGES,
            dpi=config.OCR_DPI,
            max_pages=config.OCR_MAX_PAGES,
            min_page_text_chars=config.OCR_MIN_PAGE_TEXT_CHARS,
            timeout_seconds=config.OCR_TIMEOUT_SECONDS,
            images_enabled=config.OCR_IMAGES_ENABLED,
            image_min_bytes=config.OCR_IMAGE_MIN_BYTES,
            image_min_confident_words=config.OCR_IMAGE_MIN_WORDS,
        ),
    )


@dataclass(frozen=True)
class _CacheKey:
    sha256: bytes
    mime_type: str
    max_spreadsheet_rows: int


class _TextCache:
    """Texts that took OCR, by content; forgets the oldest first. A mail
    thread carries the same attachment in many messages, and connectors
    extract the attachments of a changed thread again."""

    def __init__(self, max_bytes: int):
        self._max_bytes = max_bytes
        self._texts: OrderedDict[_CacheKey, str] = OrderedDict()
        self._bytes = 0

    def get(self, key: _CacheKey) -> str | None:
        return self._texts.get(key)

    def put(self, key: _CacheKey, text: str) -> None:
        cost = sys.getsizeof(text)
        if cost > self._max_bytes // 8 or key in self._texts:
            return
        while self._texts and self._bytes + cost > self._max_bytes:
            _, oldest = self._texts.popitem(last=False)
            self._bytes -= sys.getsizeof(oldest)
        self._texts[key] = text
        self._bytes += cost


class ExtractionService:
    def __init__(
        self, settings: ExtractionSettings, configuration: ConfigurationRepository
    ):
        self._ocr = settings.ocr
        self._pool = ExtractionPool(
            settings.concurrency,
            timeout_seconds=settings.ocr.timeout_seconds + _POOL_TIMEOUT_MARGIN_SECONDS,
        )
        self._docling = (
            DoclingClient(settings.docling_url) if settings.docling_url else None
        )
        self._configuration = configuration
        self._cache = _TextCache(_OCR_CACHE_MAX_BYTES)

    async def extract_text(
        self,
        data: bytes,
        mime_type: str,
        filename: str | None,
        max_spreadsheet_rows: int,
    ) -> str:
        """Raises `DoclingOverloaded` when Docling should read the file but
        is busy, and `ExtractionFailed` when the file is unreadable. A PDF
        without text yields a marker text instead, so the document is still
        indexed and the failure visible."""
        # Failing an empty file would make connectors retry it on every sync.
        if not data:
            return ""
        canonical = mime.canonical_mime_type(mime_type, filename)
        text = await self._docling_text(data, canonical, filename)
        if text is None:
            text = await self._builtin_text(
                data, canonical, filename, max_spreadsheet_rows
            )
        if canonical in mime.SPREADSHEETS:
            return filter_spreadsheet_text(text, max_spreadsheet_rows)
        return text

    async def _docling_text(
        self, data: bytes, canonical: str, filename: str | None
    ) -> str | None:
        if not mime.is_docling_candidate(canonical, filename):
            return None
        configuration = await self._configuration.get_global_configuration()
        if not configuration.docling_enabled:
            return None
        if self._docling is None:
            logger.warning(
                "Docling is enabled but DOCLING_URL is not set; using the built-in extraction"
            )
            return None
        preset = configuration.docling_quality_preset.value
        logger.debug("Converting %r with Docling (preset=%s)", filename, preset)
        try:
            return await self._docling.convert(
                data, filename or _DEFAULT_DOCLING_FILENAME, preset
            )
        except DoclingFailed as error:
            logger.warning(
                "Docling failed to convert %r, using the built-in extraction: %s",
                filename,
                error,
            )
            return None

    async def _builtin_text(
        self,
        data: bytes,
        canonical: str,
        filename: str | None,
        max_spreadsheet_rows: int,
    ) -> str:
        key = _CacheKey(hashlib.sha256(data).digest(), canonical, max_spreadsheet_rows)
        cached = self._cache.get(key)
        if cached is not None:
            logger.debug("Using the cached OCR text of %r", filename)
            return cached
        job = ExtractionJob(
            data=data,
            mime_type=canonical,
            filename=filename,
            max_spreadsheet_rows=max_spreadsheet_rows,
            ocr=self._ocr,
        )
        is_pdf = canonical == mime.PDF
        try:
            extraction = await self._pool.run(job)
        except ExtractionFailed as error:
            if not is_pdf:
                raise
            logger.warning("PDF text extraction failed for %r: %s", filename, error)
            return f"{PDF_EXTRACTION_FAILURE_REASON_PREFIX}{error}]"
        if extraction.used_ocr:
            self._cache.put(key, extraction.text)
        if is_pdf and not extraction.text.strip():
            logger.warning("PDF text extraction produced no text for %r", filename)
            return PDF_EXTRACTION_FAILURE_TEXT
        return extraction.text

    def close(self) -> None:
        self._pool.close()
