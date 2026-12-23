"""Word (.docx), PowerPoint (.pptx) and OpenDocument text."""

import re

from .archive import XmlHandler, open_archive, parse_entry, parse_xml, relationships
from .text import collapse_blank_lines


class _SkipsFallbacks(XmlHandler):
    """Markup-compatibility blocks hold the same content twice, as mc:Choice
    and as mc:Fallback for older readers; only the first is read."""

    def __init__(self) -> None:
        self._fallback_depth = 0

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "mc:Fallback":
            self._fallback_depth += 1
        elif not self._fallback_depth:
            self.on_start(name, attrs)

    def end(self, name: str) -> None:
        if name == "mc:Fallback":
            self._fallback_depth -= 1
        elif not self._fallback_depth:
            self.on_end(name)

    def text(self, data: str) -> None:
        if not self._fallback_depth:
            self.on_text(data)

    def on_start(self, name: str, attrs: dict[str, str]) -> None:
        pass

    def on_end(self, name: str) -> None:
        pass

    def on_text(self, data: str) -> None:
        pass


class _WordBody(_SkipsFallbacks):
    """Paragraphs one per line, table rows with their cells separated by tabs.
    Paragraphs in text boxes come before the paragraph that anchors them."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self._paragraphs: list[list[str]] = []
        self._cells: list[list[str]] = []
        self._rows: list[list[str]] = []
        self._run_depth = 0
        self._in_text = False

    def _emit(self, text: str) -> None:
        if self._cells:
            self._cells[-1].append(text)
        else:
            self.lines.append(text)

    def _append(self, text: str) -> None:
        if self._paragraphs:
            self._paragraphs[-1].append(text)

    def on_start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "w:p":
            self._paragraphs.append([])
        elif name == "w:r":
            self._run_depth += 1
        elif name == "w:t":
            self._in_text = True
        elif name == "w:tc":
            self._cells.append([])
        elif name == "w:tr":
            self._rows.append([])
        elif self._run_depth:
            # Outside runs, w:tab defines a tab stop rather than a tab.
            if name == "w:tab":
                self._append("\t")
            elif name in ("w:br", "w:cr"):
                self._append("\n")
            elif name == "w:noBreakHyphen":
                self._append("-")

    def on_end(self, name: str) -> None:
        if name == "w:t":
            self._in_text = False
        elif name == "w:r":
            self._run_depth -= 1
        elif name == "w:p" and self._paragraphs:
            self._emit("".join(self._paragraphs.pop()))
        elif name == "w:tc" and self._cells:
            cell = " ".join(part.strip() for part in self._cells.pop() if part.strip())
            if self._rows:
                self._rows[-1].append(cell)
            else:
                self._emit(cell)
        elif name == "w:tr" and self._rows:
            self._emit("\t".join(self._rows.pop()))

    def on_text(self, data: str) -> None:
        if self._in_text:
            self._append(data)


def docx_text(data: bytes) -> str:
    archive = open_archive(data, "DOCX")
    with archive:
        _, by_type = relationships(archive, "_rels/.rels", "DOCX")
        main = by_type.get("officeDocument", "word/document.xml").lstrip("/")
        body = _WordBody()
        parse_entry(archive, main, body, "DOCX")
    return collapse_blank_lines("\n".join(body.lines))


class _SlideText(_SkipsFallbacks):
    def __init__(self) -> None:
        super().__init__()
        self.paragraphs: list[str] = []
        self._paragraph: list[str] | None = None
        self._in_text = False

    def on_start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "a:p":
            self._paragraph = []
        elif name == "a:t":
            self._in_text = True
        elif name == "a:br" and self._paragraph is not None:
            self._paragraph.append("\n")

    def on_end(self, name: str) -> None:
        if name == "a:t":
            self._in_text = False
        elif name == "a:p" and self._paragraph is not None:
            self.paragraphs.append("".join(self._paragraph).strip())
            self._paragraph = None

    def on_text(self, data: str) -> None:
        if self._in_text and self._paragraph is not None:
            self._paragraph.append(data)


_SLIDE_PART = re.compile(r"ppt/slides/slide(\d+)\.xml")


def pptx_text(data: bytes) -> str:
    archive = open_archive(data, "PPTX")
    slides: list[str] = []
    with archive:
        numbered = [
            (int(match.group(1)), name)
            for name in archive.namelist()
            if (match := _SLIDE_PART.fullmatch(name))
        ]
        for position, (_, name) in enumerate(sorted(numbered), start=1):
            slide = _SlideText()
            parse_entry(archive, name, slide, "PPTX")
            text = "\n".join(p for p in slide.paragraphs if p)
            slides.append(f"Slide {position}\n{text}")
    return "\n\n".join(slides).strip()


# Elements without document text: tracked changes hold deleted text, and flat
# XML files also carry metadata, settings, styles and base64 images.
_ODF_SKIPPED_ELEMENTS = frozenset(
    {
        "text:tracked-changes",
        "office:meta",
        "office:settings",
        "office:scripts",
        "office:font-face-decls",
        "office:styles",
        "office:automatic-styles",
        "office:master-styles",
        "office:binary-data",
    }
)
_MAX_ODF_SPACES = 1000


class _OdfText(XmlHandler):
    """Spaces are significant in ODF text; runs of them are encoded as <text:s/>."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self._slide = 0
        self._skipped_depth = 0

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name in _ODF_SKIPPED_ELEMENTS:
            self._skipped_depth += 1
        elif self._skipped_depth:
            return
        elif name == "draw:page":
            self._slide += 1
            self.parts.append(f"Slide {self._slide}\n")
        elif name == "text:s":
            self.parts.append(" " * _space_count(attrs.get("text:c")))
        elif name == "text:tab":
            self.parts.append("\t")
        elif name == "text:line-break":
            self.parts.append("\n")

    def end(self, name: str) -> None:
        if name in _ODF_SKIPPED_ELEMENTS:
            self._skipped_depth = max(self._skipped_depth - 1, 0)
        elif self._skipped_depth:
            return
        elif name in ("text:p", "text:h", "table:table-row", "draw:page"):
            self.parts.append("\n")
        elif name == "table:table-cell":
            self.parts.append("\t")

    def text(self, data: str) -> None:
        if not self._skipped_depth:
            self.parts.append(data)


def _space_count(value: str | None) -> int:
    if value is None:
        return 1
    try:
        count = int(value)
    except ValueError:
        return 1
    return min(count, _MAX_ODF_SPACES) if count >= 0 else 1


def odf_text(data: bytes) -> str:
    """Text of an OpenDocument file (text, presentation, drawing), whose body
    lives in content.xml."""
    archive = open_archive(data, "OpenDocument file")
    with archive:
        handler = _OdfText()
        parse_entry(archive, "content.xml", handler, "OpenDocument file")
    return collapse_blank_lines("".join(handler.parts))


def flat_odf_text(data: bytes) -> str:
    handler = _OdfText()
    parse_xml(data, handler, "OpenDocument")
    return collapse_blank_lines("".join(handler.parts))
