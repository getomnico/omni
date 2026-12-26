"""PDF text with PDFium, and OCR of the pages without a text layer (scans)."""

import logging
import time
from dataclasses import dataclass

import pypdfium2 as pdfium

from .errors import ExtractionError, ToolError, ToolMissing
from .ocr import ADAPTIVE_THRESHOLD_ARGS, OcrRun
from .text import alphanumeric_count

logger = logging.getLogger(__name__)

# Longest side of a rendered page. Keeps large-format scans (plans, posters)
# from turning into images too big for Tesseract's memory and time budget.
_MAX_OCR_IMAGE_SIDE_PX = 6000.0


@dataclass
class _RecoveryStats:
    pages: int
    from_ocr: int = 0
    # Pages left without text because of the page limit or the time budget.
    skipped: int = 0


def pdf_text(data: bytes, run: OcrRun, filename: str | None) -> str:
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        raise ExtractionError(f"Failed to open PDF: {error}") from error
    try:
        pages = [_page_text(document, index) for index in range(len(document))]
        if not run.settings.enabled or all(run.has_enough_text(p) for p in pages):
            return _join_pages(pages)
        return _recover_sparse_pages(document, pages, run, filename)
    finally:
        document.close()


def _page_text(document: pdfium.PdfDocument, index: int) -> str:
    page = document[index]
    try:
        text_page = page.get_textpage()
        try:
            text = text_page.get_text_range()
        finally:
            text_page.close()
    except pdfium.PdfiumError as error:
        logger.warning("Failed to extract text from PDF page %d: %s", index + 1, error)
        return ""
    finally:
        page.close()
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _join_pages(pages: list[str]) -> str:
    return "\n\n".join(page.strip() for page in pages if page.strip())


def _recover_sparse_pages(
    document: pdfium.PdfDocument,
    pages: list[str],
    run: OcrRun,
    filename: str | None,
) -> str:
    started = time.monotonic()
    stats = _RecoveryStats(pages=len(pages))
    pages_left = run.settings.max_pages
    texts: list[str] = []
    for index, native in enumerate(pages):
        if run.has_enough_text(native):
            texts.append(native)
            continue
        if pages_left == 0 or run.expired():
            stats.skipped += 1
            texts.append(native)
            continue
        pages_left -= 1
        try:
            recognized = _recognize_page(document, index, run)
        except ToolMissing as error:
            logger.warning("OCR is unavailable: %s", error)
            pages_left = 0
            texts.append(native)
            continue
        except (ExtractionError, pdfium.PdfiumError) as error:
            logger.warning("OCR failed for PDF page %d: %s", index + 1, error)
            texts.append(native)
            continue
        if alphanumeric_count(recognized) > alphanumeric_count(native):
            stats.from_ocr += 1
            texts.append(recognized)
        else:
            texts.append(native)

    text = _join_pages(texts)
    logger.info(
        "Recovered PDF text for %r: %d pages, %d by OCR, %d skipped, %d chars in %.1fs",
        filename,
        stats.pages,
        stats.from_ocr,
        stats.skipped,
        len(text),
        time.monotonic() - started,
    )
    return text


def _recognize_page(document: pdfium.PdfDocument, index: int, run: OcrRun) -> str:
    image, dpi = _render_page(document, index, run.settings.dpi)
    text = run.tesseract(image, dpi=dpi)
    if run.has_enough_text(text):
        return text
    try:
        adaptive = run.tesseract(image, dpi=dpi, extra_args=ADAPTIVE_THRESHOLD_ARGS)
    except ToolError as error:
        logger.debug("Adaptive-threshold OCR failed: %s", error)
        return text
    return adaptive if alphanumeric_count(adaptive) > alphanumeric_count(text) else text


def render_dpi(configured_dpi: int, long_side_points: float) -> int:
    if long_side_points <= 0:
        return configured_dpi
    fitting = int(_MAX_OCR_IMAGE_SIDE_PX * 72.0 / long_side_points)
    return min(configured_dpi, max(fitting, 1))


def _render_page(
    document: pdfium.PdfDocument, index: int, configured_dpi: int
) -> tuple[bytes, int]:
    """The page as a greyscale PGM image, and the resolution it was rendered at."""
    page = document[index]
    try:
        width, height = page.get_size()
        dpi = render_dpi(configured_dpi, max(width, height))
        # pypdfium2 leaves `scale` unannotated, so its default of 1 reads as int.
        bitmap = page.render(
            scale=dpi / 72.0, grayscale=True  # pyright: ignore[reportArgumentType]
        )
        try:
            return _pgm(bitmap), dpi
        finally:
            bitmap.close()
    finally:
        page.close()


def _pgm(bitmap: pdfium.PdfBitmap) -> bytes:
    if bitmap.n_channels != 1:
        raise ExtractionError(
            f"PDFium rendered a {bitmap.n_channels}-channel bitmap instead of greyscale"
        )
    width, height, stride = bitmap.width, bitmap.height, bitmap.stride
    raw = bytes(bitmap.buffer)
    if stride != width:
        raw = b"".join(
            raw[row * stride : row * stride + width] for row in range(height)
        )
    return f"P5\n{width} {height}\n255\n".encode("ascii") + raw
