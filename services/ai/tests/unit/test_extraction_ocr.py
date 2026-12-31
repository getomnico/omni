"""OCR of scanned PDFs and images with Tesseract."""

import shutil
from dataclasses import replace

import pytest

from extraction import mime
from extraction.extractor import Extraction, ExtractionJob, extract
from extraction.ocr import OcrRun, OcrSettings, OcrText, parse_tesseract_tsv
from extraction.pdf import render_dpi
from tests.extraction_documents import OCR_SETTINGS, scanned_pdf, scanned_png, text_pdf

needs_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="Tesseract is not installed"
)

LETTER = [
    "The quarterly report shows strong growth",
    "in all regions and the budget is approved",
    "for the next fiscal year by the board",
]
IMAGE_OCR = replace(
    OCR_SETTINGS, images_enabled=True, image_min_bytes=1, image_min_confident_words=5
)


def extraction(
    data: bytes, mime_type: str, ocr: OcrSettings = OCR_SETTINGS
) -> Extraction:
    return extract(
        ExtractionJob(
            data=data,
            mime_type=mime_type,
            filename="scan",
            max_spreadsheet_rows=1000,
            ocr=ocr,
        )
    )


def test_parse_tesseract_tsv_rebuilds_lines_and_counts_confident_words():
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight"
        "\tconf\ttext\n"
        "1\t1\t0\t0\t0\t0\t0\t0\t100\t100\t-1\t\n"
        "5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t96.5\tSehr\n"
        "5\t1\t1\t1\t1\t2\t0\t0\t10\t10\t91.0\tgeehrte\n"
        "5\t1\t1\t1\t2\t1\t0\t0\t10\t10\t12.0\t~:;\n"
        "5\t1\t1\t1\t2\t2\t0\t0\t10\t10\t88.0\tDamen\n"
        "5\t1\t2\t1\t1\t1\t0\t0\t10\t10\t55.0\tGruß\n"
    )
    assert parse_tesseract_tsv(tsv) == OcrText(
        text="Sehr geehrte\nDamen\n\nGruß", confident_words=3
    )


def test_render_dpi_caps_large_pages():
    assert render_dpi(300, 841.89) == 300
    assert render_dpi(300, 3370.39) == 128
    assert render_dpi(300, 0) == 300


def test_has_enough_text_counts_only_alphanumerics():
    run = OcrRun(replace(OCR_SETTINGS, min_page_text_chars=5))
    assert not run.has_enough_text("- 1 -\n\n   ")
    assert run.has_enough_text("Seite 12")


def test_pdf_with_a_text_layer_needs_no_ocr():
    result = extraction(text_pdf(LETTER), mime.PDF)
    assert not result.used_ocr
    assert result.text == "\n".join(LETTER)


def test_scanned_pdf_has_no_text_with_ocr_off():
    result = extraction(
        scanned_pdf(LETTER), mime.PDF, replace(OCR_SETTINGS, enabled=False)
    )
    assert result == Extraction(text="", used_ocr=False)


@needs_tesseract
def test_scanned_pdf_is_read_with_ocr():
    result = extraction(scanned_pdf(LETTER), mime.PDF)
    assert result.used_ocr
    assert "quarterly report" in result.text
    assert "fiscal year" in result.text


@needs_tesseract
def test_images_are_read_only_when_image_ocr_is_on():
    image = scanned_png(LETTER)
    assert extraction(image, "image/png") == Extraction(text="", used_ocr=False)
    result = extraction(image, "image/png", IMAGE_OCR)
    assert result.used_ocr
    assert "budget is approved" in result.text


@needs_tesseract
def test_small_images_and_photos_have_no_text():
    image = scanned_png(LETTER)
    small = replace(IMAGE_OCR, image_min_bytes=len(image) + 1)
    assert extraction(image, "image/png", small) == Extraction(text="", used_ocr=False)
    wordy = replace(IMAGE_OCR, image_min_confident_words=1000)
    assert extraction(image, "image/png", wordy).text == ""
