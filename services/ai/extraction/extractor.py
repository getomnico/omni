"""Text of one file by its canonical MIME type (see `mime.canonical_mime_type`).
Runs in the extraction workers (see `pool`)."""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from . import mime
from .errors import ExtractionError, ToolError
from .html import html_to_markdown
from .legacy_word import legacy_word_text
from .mail import MAX_EMBEDDED_MESSAGE_DEPTH, eml_markdown, looks_like_mail
from .ocr import OcrRun, OcrSettings, image_text
from .office import docx_text, flat_odf_text, odf_text, pptx_text
from .outlook import msg_markdown
from .pdf import pdf_text
from .ppt import OLE_SIGNATURE, ppt_text
from .rtf import rtf_text
from .spreadsheet import spreadsheet_text
from .text import decode_text, plain_text_content

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractionJob:
    data: bytes
    # Canonical MIME type.
    mime_type: str
    filename: str | None
    max_spreadsheet_rows: int
    ocr: OcrSettings


@dataclass(frozen=True)
class Extraction:
    text: str
    # Whether OCR ran, which makes the result worth caching.
    used_ocr: bool


def extract(job: ExtractionJob) -> Extraction:
    reader = _Reader(OcrRun(job.ocr), job.max_spreadsheet_rows)
    if job.mime_type in mime.EMAILS:
        text = reader.email_text(job.data, job.mime_type, depth=0)
    else:
        text = reader.file_text(job.data, job.mime_type, job.filename)
    return Extraction(text=text, used_ocr=reader.ocr.used)


class _Reader:
    def __init__(self, ocr: OcrRun, max_spreadsheet_rows: int):
        self.ocr = ocr
        self._max_spreadsheet_rows = max_spreadsheet_rows

    def file_text(self, data: bytes, mime_type: str, filename: str | None) -> str:
        """Text of a file other than an email. Office documents whose declared
        format yields nothing are read by their actual signature."""
        recoverable = mime_type in mime.OFFICE_DOCUMENTS
        try:
            text = self._read(data, mime_type, filename)
        except ExtractionError:
            if (
                recoverable
                and (recovered := self._recover(data, mime_type)) is not None
            ):
                return recovered
            raise
        if recoverable and not text.strip():
            return self._recover(data, mime_type) or text
        return text

    def _read(self, data: bytes, mime_type: str, filename: str | None) -> str:
        if mime_type == mime.PDF:
            return pdf_text(data, self.ocr, filename)
        if mime_type in mime.IMAGES:
            settings = self.ocr.settings
            if settings.enabled and settings.images_enabled:
                return image_text(data, filename, self.ocr)
            return ""
        if mime_type == mime.MSWORD:
            return legacy_word_text(data)
        if mime_type in mime.SPREADSHEETS:
            return spreadsheet_text(data, mime_type, self._max_spreadsheet_rows)
        if mime_type in (mime.PLAIN_TEXT, mime.MARKDOWN):
            return decode_text(data)
        if mime_type == mime.HTML:
            return html_to_markdown(decode_text(data))
        if mime_type == mime.DOCX:
            return docx_text(data)
        if mime_type == mime.PPTX:
            return pptx_text(data)
        if mime_type == mime.PPT:
            return ppt_text(data)
        if mime_type == mime.ODT:
            return odf_text(data)
        if mime_type == mime.FLAT_ODF:
            return flat_odf_text(data)
        if mime_type == mime.RTF:
            return rtf_text(data)
        logger.debug("Unsupported MIME type for extraction: %r", mime_type)
        return ""

    def _recover(self, data: bytes, mime_type: str) -> str | None:
        # A .docx that is an OLE file is an old Word document saved with the
        # new extension.
        if mime_type == mime.DOCX and data.startswith(OLE_SIGNATURE):
            try:
                text = legacy_word_text(data)
            except ToolError as error:
                logger.warning("Legacy Word fallback extraction failed: %s", error)
            else:
                if text.strip():
                    return text
        return self._by_signature(data) or plain_text_content(data)

    def _by_signature(self, data: bytes) -> str | None:
        """Text of a document whose bytes are not in its declared format (a
        renamed file), found by its signature."""
        readers: list[Callable[[bytes], str]]
        if data.startswith(b"{\\rtf"):
            readers = [rtf_text]
        elif data.startswith(b"PK\x03\x04"):
            readers = [docx_text, pptx_text, odf_text]
        elif looks_like_mail(data):
            readers = [lambda raw: self.email_text(raw, mime.EML, depth=0)]
        else:
            return None
        for reader in readers:
            try:
                text = reader(data)
            except ExtractionError:
                continue
            if text.strip():
                return text
        return None

    def email_text(self, data: bytes, mime_type: str, depth: int) -> str:
        if mime_type == mime.MSG:
            return msg_markdown(data, self._attachment_text, depth)
        return eml_markdown(data, self._attachment_text, depth)

    def _attachment_text(
        self, data: bytes, declared: str, filename: str | None, depth: int
    ) -> str | None:
        if not data:
            return None
        mime_type = mime.canonical_mime_type(declared, filename)
        try:
            if mime_type in mime.EMAILS:
                if depth >= MAX_EMBEDDED_MESSAGE_DEPTH:
                    return None
                return self.email_text(data, mime_type, depth + 1)
            return self.file_text(data, mime_type, filename)
        # One unreadable attachment must not cost the message its other text.
        except Exception as error:
            logger.warning(
                "Failed to extract attachment %r of an email: %s", filename, error
            )
            return None
