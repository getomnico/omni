"""Built-in extraction of each format, run in this process."""

from email.message import EmailMessage

import pytest

from extraction import mime
from extraction.errors import ExtractionError
from extraction.extractor import ExtractionJob, extract
from extraction.html import html_to_markdown, strip_html_tags
from extraction.mail import eml_markdown
from extraction.office import docx_text
from extraction.outlook import decompress_rtf
from extraction.ppt import collect_text_records, ppt_text
from extraction.rtf import rtf_text
from extraction.spreadsheet import filter_spreadsheet_text, xlsx_text
from extraction.text import plain_text_content
from tests.extraction_documents import (
    FIXTURES,
    OCR_OFF,
    docx,
    odf,
    ods,
    ppt_record,
    pptx,
    text_pdf,
    utf16,
    xlsx,
    zip_archive,
)

SIMPLE_EML = (FIXTURES / "simple.eml").read_bytes()
SAMPLE_MSG = (FIXTURES / "sample.msg").read_bytes()


def text_of(
    data: bytes, mime_type: str, filename: str | None = None, max_rows: int = 1000
) -> str:
    job = ExtractionJob(
        data=data,
        mime_type=mime.canonical_mime_type(mime_type, filename),
        filename=filename,
        max_spreadsheet_rows=max_rows,
        ocr=OCR_OFF,
    )
    return extract(job).text


def test_plain_text_and_markdown_are_returned_as_is():
    assert text_of(b"Hello, world!", "text/plain") == "Hello, world!"
    assert (
        text_of(b"# Title\n\nSome content", "text/markdown")
        == "# Title\n\nSome content"
    )
    assert (
        text_of(b"Hello, world!", "application/octet-stream", "notes.txt")
        == "Hello, world!"
    )


def test_csv_keeps_its_rows():
    text = text_of(b"name,age\nAlice,30\nBob,25", "text/csv")
    assert "Alice" in text and "Bob" in text


def test_html_becomes_markdown_with_image_descriptions():
    html = (
        b"<html><head><style>p{color:red}</style><script>track()</script></head><body>"
        b"<h1>Title</h1><p>Hello <b>world</b></p>"
        b'<img src="https://example.com/org.png" alt="Org chart">'
        b"<table><tr><th>Name</th></tr><tr><td>Alice</td></tr></table></body></html>"
    )
    text = text_of(html, "text/html")
    assert "# Title" in text
    assert "Hello **world**" in text
    assert "Org chart" in text
    assert "org.png" not in text
    assert "| Name |" in text and "| Alice |" in text
    assert "track()" not in text and "color:red" not in text


def test_html_too_deeply_nested_for_markdown_falls_back_to_plain_text():
    html = "<div>" * 5000 + "Deep text" + "</div>" * 5000
    assert html_to_markdown(html) == "Deep text"


def test_strip_html_tags_drops_scripts_and_decodes_entities():
    stripped = strip_html_tags(
        "<div><script>var x=1;</script>Hello <b>world</b>&nbsp;&amp; bye</div>"
    )
    assert "Hello world" in stripped
    assert "&" in stripped
    assert "var x=1" not in stripped
    assert "<" not in stripped
    styled = strip_html_tags("<style>body{color:red}</style><p>visible</p>")
    assert "visible" in styled and "color:red" not in styled


def test_docx_keeps_runs_entities_and_paragraphs():
    data = docx(
        '<w:p><w:r><w:t xml:space="preserve">Hello </w:t></w:r>'
        "<w:r><w:t>world &amp; friends</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Next paragraph</w:t></w:r></w:p>"
    )
    assert text_of(data, "application/octet-stream", "example.docx") == (
        "Hello world & friends\nNext paragraph"
    )


def test_docx_tables_become_tab_separated_rows():
    data = docx(
        "<w:p><w:r><w:t>Before table</w:t></w:r></w:p>"
        "<w:tbl><w:tr>"
        "<w:tc><w:p><w:r><w:t>Name</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>Age</w:t></w:r></w:p></w:tc>"
        "</w:tr><w:tr>"
        "<w:tc><w:p><w:r><w:t>Alice</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>30</w:t></w:r></w:p></w:tc>"
        "</w:tr></w:tbl>"
        "<w:p><w:r><w:t>After table</w:t></w:r></w:p>"
    )
    assert text_of(data, mime.DOCX) == "Before table\nName\tAge\nAlice\t30\nAfter table"


def test_docx_reads_tabs_and_breaks_only_inside_runs_and_skips_fallbacks():
    data = docx(
        '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
        "<w:r><w:t>A</w:t><w:tab/><w:t>B</w:t><w:br/><w:t>C</w:t></w:r>"
        "<w:r><mc:AlternateContent><mc:Choice><w:t>new</w:t></mc:Choice>"
        "<mc:Fallback><w:t>old</w:t></mc:Fallback></mc:AlternateContent></w:r></w:p>"
    )
    assert text_of(data, mime.DOCX) == "A\tB\nCnew"


def test_broken_docx_packages_are_errors():
    empty_zip = zip_archive({})
    for data in (b"not a ZIP archive", empty_zip):
        with pytest.raises(ExtractionError):
            docx_text(data)
    with pytest.raises(ExtractionError):
        text_of(empty_zip, mime.DOCX)


def test_mislabelled_office_documents_are_read_by_their_content():
    mail = (
        b"Return-Path: <a@example.com>\r\nReceived: from x\r\n\tby y\r\n"
        b"From: a@example.com\r\nSubject: Wichtel\r\n\r\nNeue Wichtel"
    )
    text = text_of(mail, mime.DOCX)
    assert text.startswith("# Wichtel")
    assert "Neue Wichtel" in text
    assert "Return-Path" not in text
    assert text_of(b"{\\rtf1\\ansi Hallo}", mime.DOCX) == "Hallo"
    assert text_of(pptx(["Saved as docx"]), mime.DOCX) == "Slide 1\nSaved as docx"
    assert text_of(b"Dear team,\n\nplain text", mime.DOCX) == "Dear team,\n\nplain text"


def test_pptx_numbers_slides():
    assert text_of(pptx(["Welcome slide", "Second slide"]), mime.PPTX) == (
        "Slide 1\nWelcome slide\n\nSlide 2\nSecond slide"
    )


def test_xlsx_keeps_only_textual_cells():
    data = xlsx(
        [
            ["Name", "Age", "Cost"],
            ["Alice", "30", "$10.00"],
            ["123", "456", "2024-01-31"],
            ["Q4 revenue", "1.2e6", "12%"],
            ["東京", "99", "---"],
        ]
    )
    text = text_of(data, mime.XLSX)
    assert text.startswith("Sheet: Sheet1\nName\tAge\tCost\nAlice\n")
    assert "Q4 revenue" in text and "東京" in text
    for number in ("30", "$10.00", "123", "1.2e6", "2024-01-31"):
        assert number not in text


def test_xlsx_resolves_shared_strings_and_stops_at_the_row_limit():
    data = xlsx([["Name", "Age"], ["Alice", "30"]], shared_strings=True)
    assert text_of(data, mime.XLSX) == "Sheet: Sheet1\nName\tAge\nAlice"
    limited = xlsx_text(xlsx([["Header"], ["Alice"], ["Bob"], ["Carol"]]), 2)
    assert limited == "Sheet: Sheet1\nHeader\nAlice"


def test_ods_is_read_with_calamine():
    data = ods("Kosten", [["Name", "Betrag"], ["Miete", 1200.0], ["Strom", "Abschlag"]])
    assert text_of(data, "application/octet-stream", "kosten.ods") == (
        "Sheet: Kosten\nName\tBetrag\nMiete\nStrom\tAbschlag"
    )


def test_unreadable_workbook_has_no_text():
    assert text_of(b"not a workbook", mime.XLS) == ""


def test_filter_spreadsheet_text_keeps_textual_cells_of_rows_and_markdown_tables():
    text = (
        "Sheet: Sheet1\n"
        "Name\tAge\tCost\n"
        "Alice\t30\t$10.00\n"
        "123\t456\n"
        "| Product | Count | Price |\n"
        "| --- | --- | --- |\n"
        "| Widget A | 100 | $9.99 |\n"
        "| 111 | 222 |\n"
    )
    assert filter_spreadsheet_text(text, None) == (
        "Sheet: Sheet1\nName\tAge\tCost\nAlice\n| Product | Count | Price |\n| Widget A |"
    )


def test_filter_spreadsheet_text_counts_rows_after_filtering():
    text = "Name\tAge\n123\t456\nAlice\t30\nBob\t40\nCarol\t50\n"
    assert filter_spreadsheet_text(text, 2) == "Name\tAge\nAlice"


def test_odt_keeps_spaces_tabs_and_entities_and_drops_tracked_deletions():
    content = (
        "<office:document-content><office:body><office:text>"
        "<text:h>Protokoll &amp; Beschl&#252;sse</text:h>"
        '<text:p>Ort:<text:tab/>Wald<text:s text:c="2"/>kindergarten '
        "<text:span>Trolle</text:span></text:p>"
        "<text:tracked-changes><text:changed-region><text:deletion><text:p>gelöscht</text:p>"
        "</text:deletion></text:changed-region></text:tracked-changes>"
        "<table:table><table:table-row><table:table-cell><text:p>A</text:p></table:table-cell>"
        "<table:table-cell><text:p>B</text:p></table:table-cell></table:table-row></table:table>"
        "</office:text></office:body></office:document-content>"
    )
    text = text_of(odf(content), "application/octet-stream", "brief.odt")
    assert "Protokoll & Beschlüsse" in text
    assert "Ort:\tWald  kindergarten Trolle" in text
    assert "A" in text and "B" in text
    assert "gelöscht" not in text


def test_odp_numbers_slides():
    content = (
        "<office:document-content><office:body><office:presentation>"
        "<draw:page><draw:frame><draw:text-box><text:p>Neubau</text:p></draw:text-box>"
        "</draw:frame></draw:page>"
        "<draw:page><draw:frame><draw:text-box><text:p>Kosten</text:p></draw:text-box>"
        "</draw:frame></draw:page>"
        "</office:presentation></office:body></office:document-content>"
    )
    data = odf(content, "application/vnd.oasis.opendocument.presentation")
    text = text_of(data, "application/vnd.oasis.opendocument.presentation")
    assert "Slide 1\nNeubau" in text
    assert "Slide 2\nKosten" in text


def test_flat_odf_keeps_only_the_body():
    xml = (
        "<office:document><office:meta><dc:title>Titel</dc:title></office:meta>"
        "<office:settings><config:config-item>true</config:config-item></office:settings>"
        "<office:body><office:text><text:p>Hallo</text:p>"
        "<draw:frame><draw:image><office:binary-data>iVBORw0KGgo=</office:binary-data>"
        "</draw:image></draw:frame>"
        "<text:p>Welt</text:p></office:text></office:body></office:document>"
    )
    assert text_of(
        xml.encode(), "application/vnd.oasis.opendocument.text-flat-xml"
    ) == ("Hallo\nWelt")


def test_rtf_text():
    rtf = (
        b"{\\rtf1\\ansi\\ansicpg1252\\deff0{\\fonttbl{\\f0 Arial;}}"
        b"{\\colortbl;\\red0\\green0\\blue0;}{\\*\\generator Word;}{\\info{\\title Titel}}\n"
        b"\\pard\\f0 Einwilligung der Eltern\\par\n"
        b"Gr\\'fc\\'dfe \\u8364? 5\\tab Ende\\par\n"
        b"{\\*\\bkmkstart x}\\{literal\\}}"
    )
    assert (
        text_of(rtf, "text/rtf")
        == "Einwilligung der Eltern\nGrüße € 5\tEnde\n{literal}"
    )
    with pytest.raises(ExtractionError):
        rtf_text(b"plain")


def test_ppt_collects_text_of_nested_records_and_skips_masters():
    text_chars_atom, text_bytes_atom = 0x0FA0, 0x0FA8
    slide_list_with_text, main_master = 0x0FF0, 0x03F8
    shape_text = ppt_record(
        0x000F,
        0xF00D,
        ppt_record(0, text_chars_atom, utf16("Geschäftsführung\rVorstand")),
    )
    slide = ppt_record(0x000F, 0x03EE, shape_text)
    master = ppt_record(
        0x000F, main_master, ppt_record(0, text_chars_atom, utf16("Klicken Sie"))
    )
    master_list = ppt_record(
        0x001F, slide_list_with_text, ppt_record(0, text_bytes_atom, b"Titel")
    )
    slide_list = ppt_record(
        0x000F,
        slide_list_with_text,
        ppt_record(0, text_bytes_atom, b"Organigramm\x0bTrolle"),
    )
    # A truncated record at the end is ignored.
    stream = master_list + slide_list + master + slide + b"\0\0\xa0\x0f\xff\0\0\0x"
    blocks: list[str] = []
    collect_text_records(memoryview(stream), 0, blocks)
    assert blocks == ["Organigramm\nTrolle", "Geschäftsführung\nVorstand"]


def test_ppt_needs_a_compound_file():
    with pytest.raises(ExtractionError):
        ppt_text(b"PK\x03\x04 not a ppt")


def test_unsupported_and_image_files_have_no_text():
    assert text_of(b"PK\x03\x04", "application/zip") == ""
    assert text_of(b"\x89PNG\r\n\x1a\n", "image/png") == ""


def test_pdf_text_layer_is_read_without_ocr():
    data = text_pdf(["Hello from a text PDF", "Second line here"])
    assert (
        text_of(data, "application/x-pdf") == "Hello from a text PDF\nSecond line here"
    )


def test_broken_pdf_is_an_error():
    with pytest.raises(ExtractionError):
        text_of(b"%PDF-1.4\nnot really", mime.PDF)


def test_mime_from_extension():
    assert mime.mime_from_extension("report.pdf") == mime.PDF
    assert mime.mime_from_extension("data.xlsx") == mime.XLSX
    assert mime.mime_from_extension("archive.zip") is None
    assert mime.mime_from_extension("README") is None


@pytest.mark.parametrize(
    ("declared", "filename", "expected"),
    [
        ("application/vnd.ms-word.document.macroEnabled.12", None, mime.DOCX),
        ("application/octet-stream", "vorlage.DOTX", mime.DOCX),
        ("application/x-msword", None, mime.MSWORD),
        ("application/vnd.ms-excel.sheet.binary.macroEnabled.12", None, mime.XLS),
        ("", "liste.xlsm", mime.XLSX),
        (
            "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
            None,
            mime.PPTX,
        ),
        ("application/octet-stream", "folien.pps", mime.PPT),
        ("application/vnd.oasis.opendocument.presentation", None, mime.ODT),
        ("application/vnd.sun.xml.writer", None, mime.ODT),
        ("application/octet-stream", "alt.sxc", mime.ODT),
        ("application/vnd.oasis.opendocument.spreadsheet-template", None, mime.ODS),
        ("application/octet-stream", "flach.fodt", mime.FLAT_ODF),
        ("text/rtf", None, mime.RTF),
        ("text/plain; charset=utf-8", "weitergeleitet.eml", mime.EML),
        ("text/plain", "notiz.txt", mime.PLAIN_TEXT),
        ("Application/PDF", "scan.pdf", mime.PDF),
        ("application/zip", "brief.docx", "application/zip"),
        ("application/octet-stream", "Scan.TIFF", "image/tiff"),
        ("application/octet-stream", "vorlage.dot", mime.MSWORD),
    ],
)
def test_canonical_mime_type(declared: str, filename: str | None, expected: str):
    assert mime.canonical_mime_type(declared, filename) == expected


@pytest.mark.parametrize(
    "declared",
    [
        "application/pdf",
        "application/x-pdf",
        mime.DOCX,
        mime.XLSX,
        mime.PPTX,
        "application/msword",
        "application/vnd.ms-excel",
        "application/vnd.ms-powerpoint",
        "text/html",
        "application/xhtml+xml",
        "text/markdown",
        "text/x-markdown",
        "text/asciidoc",
        "application/x-latex",
        "text/x-latex",
        "text/csv",
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/tiff",
        "image/bmp",
        "image/webp",
    ],
)
def test_docling_reads_these_types(declared: str):
    assert mime.is_docling_candidate(mime.canonical_mime_type(declared, None), None)


@pytest.mark.parametrize(
    "declared",
    [
        "text/plain",
        "application/json",
        "image/svg+xml",
        "application/zip",
        "application/octet-stream",
        "",
    ],
)
def test_docling_does_not_read_these_types(declared: str):
    assert not mime.is_docling_candidate(mime.canonical_mime_type(declared, None), None)


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("report.pdf", True),
        ("REPORT.PDF", True),
        ("Doc.DOCX", True),
        ("sheet.xlsx", True),
        ("slides.pptx", True),
        ("old.doc", True),
        ("old.xls", True),
        ("old.ppt", True),
        ("page.htm", True),
        ("page.xhtml", True),
        ("readme.markdown", True),
        ("guide.adoc", True),
        ("guide.asciidoc", True),
        ("paper.tex", True),
        ("paper.latex", True),
        ("data.csv", True),
        ("photo.jpg", True),
        ("scan.tif", True),
        ("image.webp", True),
        ("file.txt", False),
        ("data.json", False),
        ("archive.zip", False),
        ("noext", False),
        ("pdf", False),
        (None, False),
    ],
)
def test_docling_reads_unlabelled_files_by_extension(
    filename: str | None, expected: bool
):
    canonical = mime.canonical_mime_type("application/octet-stream", filename)
    assert mime.is_docling_candidate(canonical, filename) is expected


def test_plain_text_content_rejects_binary_and_blank_data():
    assert plain_text_content(b"Liebe Eltern,\r\nanbei") == "Liebe Eltern,\r\nanbei"
    assert plain_text_content(b"PK\x03\x04\x00\x00") is None
    assert plain_text_content(b"   ") is None


def test_eml_becomes_markdown():
    text = text_of(SIMPLE_EML, mime.EML)
    assert text == (
        "# test\n\n**From:** sender@example.test\n**To:** recipient@example.test\n"
        "**Date:** 2017-01-08T20:37:44+02:00\n\n---\n\nHello world!"
    )
    assert text_of(SIMPLE_EML, "application/octet-stream", "message.eml") == text


def test_eml_without_plain_text_uses_the_html_body():
    eml = (
        b"From: sender@example.com\r\nTo: rcpt@example.com\r\nSubject: HTML only\r\n"
        b"Content-Type: text/html\r\n\r\n<p>Hello from <b>HTML</b></p>"
    )
    text = text_of(eml, mime.EML)
    assert text.startswith("# HTML only")
    assert "Hello from **HTML**" in text


def test_eml_without_subject():
    text = text_of(
        b"From: sender@example.com\r\nTo: rcpt@example.com\r\n\r\nBody text", mime.EML
    )
    assert text.startswith("# (no subject)")
    assert "Body text" in text


def test_eml_labelled_as_text_includes_attachments_and_forwarded_messages():
    inner = (
        "From: a@example.com\r\nTo: b@example.com\r\nSubject: Inner\r\n"
        "Content-Type: text/plain\r\n\r\nInner body"
    )
    eml = (
        "From: sender@example.com\r\nTo: rcpt@example.com\r\nSubject: Outer\r\n"
        'MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary="b1"\r\n\r\n'
        "--b1\r\nContent-Type: text/plain\r\n\r\nOuter body\r\n"
        '--b1\r\nContent-Type: text/csv; name="data.csv"\r\n'
        'Content-Disposition: attachment; filename="data.csv"\r\n'
        "Content-Transfer-Encoding: base64\r\n\r\nYSxiCjEsMgo=\r\n"
        '--b1\r\nContent-Type: message/rfc822; name="fwd.eml"\r\n'
        'Content-Disposition: attachment; filename="fwd.eml"\r\n\r\n'
        f"{inner}\r\n--b1--\r\n"
    )
    text = text_of(eml.encode(), "text/plain", "message.eml")
    assert text.startswith("# Outer")
    assert "Outer body" in text
    assert "[Attachment: data.csv]\na,b\n1,2" in text
    assert "[Attachment: fwd.eml]\n# Inner" in text
    assert "Inner body" in text
    assert "YSxiCjEsMgo=" not in text


def test_eml_attachments_go_to_the_attachment_extractor():
    eml = (
        b"From: a@example.com\r\nSubject: Scan\r\nMIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="b"\r\n\r\n'
        b"--b\r\nContent-Type: text/plain\r\n\r\nSiehe Anhang\r\n"
        b'--b\r\nContent-Type: application/pdf; name="scan.pdf"\r\n'
        b'Content-Disposition: attachment; filename="scan.pdf"\r\n'
        b"Content-Transfer-Encoding: base64\r\n\r\nJVBERi0=\r\n--b--\r\n"
    )
    seen: list[tuple[bytes, str, str | None, int]] = []

    def extract_attachment(
        data: bytes, mime_type: str, filename: str | None, depth: int
    ):
        seen.append((data, mime_type, filename, depth))
        return "OCR-Text"

    text = eml_markdown(eml, extract_attachment)
    assert seen == [(b"%PDF-", "application/pdf", "scan.pdf", 0)]
    assert text.startswith("# Scan")
    assert "Siehe Anhang" in text
    assert text.endswith("[Attachment: scan.pdf]\nOCR-Text")


def test_forwarded_messages_are_read_three_levels_deep():
    message = EmailMessage()
    message["From"] = "level4@example.com"
    message["Subject"] = "Level 4"
    message.set_content("Body 4")
    for level in (3, 2, 1, 0):
        outer = EmailMessage()
        outer["From"] = f"level{level}@example.com"
        outer["Subject"] = f"Level {level}"
        outer.set_content(f"Body {level}")
        outer.add_attachment(message)
        message = outer
    text = text_of(message.as_bytes(), mime.EML)
    for level in range(4):
        assert f"Body {level}" in text
    assert "Body 4" not in text


def test_msg_becomes_markdown():
    text = text_of(SAMPLE_MSG, "application/vnd.ms-outlook")
    assert text == (
        "# This is the subject\n\n**From:** peterpan@neverland.com\n"
        "**To:** crocodile@neverland.com\n**Date:** 2016-12-03T18:08:54+00:00\n\n---\n\n"
        "This is a message"
    )
    assert text_of(SAMPLE_MSG, "application/octet-stream", "email.msg") == text


def test_decompress_rtf_examples_of_the_specification():
    simple = bytes.fromhex(
        "2d0000002b0000004c5a4675f1c5c7a703000a007263706731323542320af32068656c0900"
        "20627705b06c647d0a800fa0"
    )
    assert (
        decompress_rtf(simple) == b"{\\rtf1\\ansi\\ansicpg1252\\pard hello world}\r\n"
    )
    overlapping = bytes.fromhex(
        "1a0000001c0000004c5a4675e2d44b51410004205758595a0d6e7d010eb0"
    )
    assert decompress_rtf(overlapping) == b"{\\rtf1 WXYZWXYZWXYZWXYZWXYZ}"
