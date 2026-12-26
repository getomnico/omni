"""OCR with Tesseract, which reads images from standard input."""

import logging
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass

from .errors import ToolFailed
from .text import alphanumeric_count, run_tool

logger = logging.getLogger(__name__)

# Tesseract's default global (Otsu) threshold can turn a photographed page with
# a grey or uneven background into an empty image; Sauvola's local threshold
# reads such pages.
ADAPTIVE_THRESHOLD_ARGS = ("-c", "thresholding_method=2")
# Page segmentation with orientation detection. Tesseract's default mode reads
# a page scanned sideways or upside down as garbage; this one turns it first.
_AUTO_ORIENTATION_ARGS = ("--psm", "1")
# An image counts as a document when enough words are read with this
# confidence; photos yield a few uncertain fragments.
_CONFIDENT_WORD_MIN_CONFIDENCE = 75.0
# Words below this confidence are left out of an image's text as noise.
_KEPT_WORD_MIN_CONFIDENCE = 40.0


@dataclass(frozen=True)
class OcrSettings:
    enabled: bool
    # Tesseract language codes joined with '+', e.g. "deu+eng".
    languages: str
    dpi: int
    # Most pages OCR'd per PDF.
    max_pages: int
    # Pages with fewer alphanumeric characters than this count as having no text.
    min_page_text_chars: int
    # Time budget for all OCR of one extraction request, attachments included.
    timeout_seconds: float
    # OCR of image files (scans, photos).
    images_enabled: bool
    # Smaller images are icons and logos rather than scans.
    image_min_bytes: int
    image_min_confident_words: int


class OcrRun:
    """OCR state of one extraction request."""

    def __init__(self, settings: OcrSettings):
        self.settings = settings
        self.deadline = time.monotonic() + settings.timeout_seconds
        # Whether Tesseract ran, which makes the result worth caching.
        self.used = False

    def expired(self) -> bool:
        return time.monotonic() >= self.deadline

    def has_enough_text(self, text: str) -> bool:
        return alphanumeric_count(text) >= self.settings.min_page_text_chars

    def tesseract(
        self,
        image: bytes,
        *,
        dpi: int | None,
        extra_args: Sequence[str] = (),
        tsv: bool = False,
    ) -> str:
        self.used = True
        args = [
            "tesseract",
            "stdin",
            "stdout",
            "-l",
            self.settings.languages,
            *_AUTO_ORIENTATION_ARGS,
        ]
        if dpi is not None:
            args += ["--dpi", str(dpi)]
        args += extra_args
        if tsv:
            args.append("tsv")
        # Concurrency is bounded by the extraction workers; OpenMP threads on
        # top of that oversubscribe small CPUs badly.
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        return run_tool(args, stdin=image, deadline=self.deadline, env=env)


@dataclass(frozen=True)
class OcrText:
    text: str
    confident_words: int


def parse_tesseract_tsv(tsv: str) -> OcrText:
    """Rebuilds lines and paragraphs from Tesseract's TSV output, dropping
    low-confidence words, and counts the words read with confidence."""
    parts: list[str] = []
    confident_words = 0
    current_line: tuple[str, str, str, str] | None = None
    for row in tsv.split("\n")[1:]:
        columns = row.split("\t")
        # level, page, block, paragraph, line, word, left, top, width, height, conf, text
        if len(columns) != 12:
            continue
        level, page, block, paragraph, line = columns[:5]
        word = columns[11].strip()
        if level != "5" or not word:
            continue
        try:
            confidence = float(columns[10])
        except ValueError:
            confidence = -1.0
        if (
            confidence >= _CONFIDENT_WORD_MIN_CONFIDENCE
            and sum(1 for char in word if char.isalpha()) >= 3
        ):
            confident_words += 1
        if confidence < _KEPT_WORD_MIN_CONFIDENCE:
            continue
        line_key = (page, block, paragraph, line)
        if current_line is not None:
            if current_line == line_key:
                parts.append(" ")
            else:
                parts.append("\n")
                if current_line[:3] != line_key[:3]:
                    parts.append("\n")
        current_line = line_key
        parts.append(word)
    return OcrText(text="".join(parts), confident_words=confident_words)


def image_text(data: bytes, filename: str | None, run: OcrRun) -> str:
    """OCR text of an image, or none when it is small (an icon or logo) or too
    few words are read with confidence (a photo)."""
    settings = run.settings
    if len(data) < settings.image_min_bytes:
        logger.debug("Skipping OCR of small image %r (%d bytes)", filename, len(data))
        return ""
    started = time.monotonic()
    try:
        tsv = run.tesseract(data, dpi=None, tsv=True)
    except ToolFailed as error:
        logger.warning("Tesseract could not read image %r: %s", filename, error)
        return ""
    ocr = parse_tesseract_tsv(tsv)
    elapsed = time.monotonic() - started
    if ocr.confident_words < settings.image_min_confident_words:
        logger.debug(
            "No document text in image %r: %d confident words in %.1fs",
            filename,
            ocr.confident_words,
            elapsed,
        )
        return ""
    logger.info(
        "OCR'd image %r: %d confident words, %d chars in %.1fs",
        filename,
        ocr.confident_words,
        len(ocr.text),
        elapsed,
    )
    return ocr.text
