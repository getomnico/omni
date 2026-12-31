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
from .pool import ExtractionFailed, ExtractionInterrupted, ExtractionPool
from .spreadsheet import filter_spreadsheet_text

logger = logging.getLogger(__name__)

# The OCR budget covers Tesseract only; parsing and rendering come on top.
_POOL_TIMEOUT_MARGIN_SECONDS = 300
_OCR_CACHE_MAX_BYTES = 32 * 1024 * 1024
_DEFAULT_DOCLING_FILENAME = "document"
# A file whose worker crashed or ran out of time this often is given up on,
# so that connectors stop sending it again. Counted per server process.
_MAX_INTERRUPTED_ATTEMPTS = 2
_INTERRUPTED_FILES_REMEMBERED = 1000
_TRUNCATION_NOTE = (
    "\n\n[Content truncated because extracted text exceeded the configured byte limit.]"
)


def truncate_to_bytes(text: str, max_bytes: int) -> str:
    """Cuts `text` to at most `max_bytes` of UTF-8, note included."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    note = _TRUNCATION_NOTE if max_bytes > len(_TRUNCATION_NOTE) else ""
    kept = encoded[: max_bytes - len(note)].decode("utf-8", errors="ignore")
    return kept + note


@dataclass(frozen=True)
class ExtractionSettings:
    concurrency: int
    docling_url: str | None
    ocr: OcrSettings


def extraction_settings() -> ExtractionSettings:
    return ExtractionSettings(
        concurrency=config.AI_EXTRACTION_WORKERS,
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
        # Interrupted attempts by content hash, oldest first.
        self._interrupted: OrderedDict[bytes, int] = OrderedDict()

    async def extract_text(
        self,
        data: bytes,
        mime_type: str,
        filename: str | None,
        max_spreadsheet_rows: int,
        max_text_bytes: int | None = None,
    ) -> str:
        """Raises `DoclingOverloaded` when Docling should read the file but
        is busy, `ExtractionBusy` when every worker is, `ExtractionInterrupted`
        when the worker crashed or ran out of time, and `ExtractionFailed`
        when the file is unreadable. A PDF without text yields a marker text
        instead, so the document is still indexed and the failure visible.
        The text is cut to `max_text_bytes` of UTF-8 when given."""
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
            text = filter_spreadsheet_text(text, max_spreadsheet_rows)
        if max_text_bytes is not None:
            text = truncate_to_bytes(text, max_text_bytes)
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
        digest = hashlib.sha256(data).digest()
        key = _CacheKey(digest, canonical, max_spreadsheet_rows)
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
            try:
                extraction = await self._pool.run(job)
            except ExtractionInterrupted as error:
                if not self._give_up_after_interruption(digest):
                    raise
                logger.warning(
                    "Giving up on %r after %d interrupted attempts",
                    filename,
                    _MAX_INTERRUPTED_ATTEMPTS,
                )
                raise ExtractionFailed(str(error)) from error
        except ExtractionFailed as error:
            if not is_pdf:
                raise
            logger.warning("PDF text extraction failed for %r: %s", filename, error)
            return f"{PDF_EXTRACTION_FAILURE_REASON_PREFIX}{error}]"
        self._interrupted.pop(digest, None)
        if extraction.used_ocr:
            self._cache.put(key, extraction.text)
        if is_pdf and not extraction.text.strip():
            logger.warning("PDF text extraction produced no text for %r", filename)
            return PDF_EXTRACTION_FAILURE_TEXT
        return extraction.text

    def _give_up_after_interruption(self, digest: bytes) -> bool:
        """Counts an interrupted attempt at the file; true once it had enough."""
        attempts = self._interrupted.pop(digest, 0) + 1
        if attempts >= _MAX_INTERRUPTED_ATTEMPTS:
            return True
        self._interrupted[digest] = attempts
        while len(self._interrupted) > _INTERRUPTED_FILES_REMEMBERED:
            self._interrupted.popitem(last=False)
        return False

    def close(self) -> None:
        self._pool.close()
