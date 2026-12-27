"""Spreadsheets, indexed by their textual cells: numbers, dates and amounts
are left out, as they make poor search terms and crowd out the text."""

import io
import logging
import re
import zipfile

from python_calamine import CalamineError, CalamineWorkbook

from . import mime
from .archive import StopParsing, XmlHandler, open_archive, parse_entry, relationships
from .errors import ExtractionError

logger = logging.getLogger(__name__)

DEFAULT_MAX_ROWS = 1000

_MAX_SHARED_STRINGS_CHARS = 32 * 1024 * 1024
_MAX_SHARED_STRING_COUNT = 1_000_000
_NUMBER_DECORATION = str.maketrans("", "", ",_ $€£¥₹%+")


def _is_numeric_like(cell: str) -> bool:
    normalized = cell.strip()
    if not normalized:
        return False
    if normalized.startswith("(") and normalized.endswith(")") and len(normalized) > 2:
        normalized = f"-{normalized[1:-1]}"
    normalized = normalized.translate(_NUMBER_DECORATION)
    if not normalized:
        return False
    try:
        float(normalized)
    except ValueError:
        return False
    return True


def is_textual_cell(cell: str) -> bool:
    trimmed = cell.strip()
    if not trimmed or _is_numeric_like(trimmed):
        return False
    return any(char.isalpha() for char in trimmed)


def _filter_markdown_table_row(line: str) -> str | None:
    trimmed = line.strip()
    if "|" not in trimmed:
        return None
    cells = [cell.strip() for cell in trimmed.strip("|").split("|")]
    textual = [cell for cell in cells if is_textual_cell(cell)]
    return f"| {' | '.join(textual)} |" if textual else ""


def filter_spreadsheet_text(text: str, max_rows: int | None) -> str:
    """Keeps the textual cells of tab-separated rows, Markdown table rows (as
    Docling writes them) and lines, up to `max_rows` rows."""
    rows: list[str] = []
    for line in text.split("\n"):
        if max_rows is not None and len(rows) >= max_rows:
            break
        if "\t" in line:
            cells = [cell.strip() for cell in line.split("\t")]
            textual = [cell for cell in cells if is_textual_cell(cell)]
            if textual:
                rows.append("\t".join(textual))
        elif (row := _filter_markdown_table_row(line)) is not None:
            if row:
                rows.append(row)
        elif is_textual_cell(line):
            rows.append(line.strip())
    return "\n".join(rows).strip()


def _local_name(name: str) -> str:
    return name.rpartition(":")[2]


class _SharedStrings(XmlHandler):
    def __init__(self) -> None:
        self.strings: list[str] = []
        self._current: list[str] | None = None
        self._in_text = False
        self._chars = 0

    def start(self, name: str, attrs: dict[str, str]) -> None:
        local = _local_name(name)
        if local == "si":
            self._current = []
        elif local == "t" and self._current is not None:
            self._in_text = True

    def end(self, name: str) -> None:
        local = _local_name(name)
        if local == "t":
            self._in_text = False
        elif local == "si" and self._current is not None:
            value = "".join(self._current)
            self._chars += len(value)
            if self._chars > _MAX_SHARED_STRINGS_CHARS:
                raise ExtractionError(
                    f"XLSX shared strings exceed {_MAX_SHARED_STRINGS_CHARS} characters"
                )
            if len(self.strings) >= _MAX_SHARED_STRING_COUNT:
                raise ExtractionError(
                    f"XLSX shared strings exceed {_MAX_SHARED_STRING_COUNT} items"
                )
            self.strings.append(value)
            self._current = None

    def text(self, data: str) -> None:
        if self._in_text and self._current is not None:
            self._current.append(data)


class _WorkbookSheets(XmlHandler):
    def __init__(self) -> None:
        self.sheets: list[tuple[str, str]] = []

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if _local_name(name) != "sheet":
            return
        rel_id = next(
            (
                value
                for key, value in attrs.items()
                if ":" in key and _local_name(key) == "id"
            ),
            None,
        )
        if rel_id is not None:
            self.sheets.append((attrs.get("name", "Sheet"), rel_id))


class _SheetRows(XmlHandler):
    def __init__(self, shared_strings: list[str], rows_left: int) -> None:
        self.lines: list[str] = []
        self._shared_strings = shared_strings
        self._rows_left = rows_left
        self._row: list[str] | None = None
        self._cell_type: str | None = None
        self._value: list[str] = []
        self._inline: list[str] = []
        self._in_value = False
        self._in_inline = False

    def start(self, name: str, attrs: dict[str, str]) -> None:
        local = _local_name(name)
        if local == "row":
            self._row = []
        elif self._row is None:
            return
        elif local == "c":
            self._cell_type = attrs.get("t")
            self._value = []
            self._inline = []
        elif local == "v":
            self._in_value = True
        elif local == "t":
            self._in_inline = True

    def end(self, name: str) -> None:
        local = _local_name(name)
        if local == "v":
            self._in_value = False
        elif local == "t":
            self._in_inline = False
        elif local == "c" and self._row is not None:
            cell = self._cell_text().strip()
            if is_textual_cell(cell):
                self._row.append(cell)
        elif local == "row" and self._row is not None:
            if self._row:
                self.lines.append("\t".join(self._row))
                if len(self.lines) >= self._rows_left:
                    raise StopParsing
            self._row = None

    def text(self, data: str) -> None:
        if self._in_value:
            self._value.append(data)
        elif self._in_inline:
            self._inline.append(data)

    def _cell_text(self) -> str:
        value = "".join(self._value)
        if self._cell_type == "s":
            try:
                return self._shared_strings[int(value.strip())]
            except (ValueError, IndexError):
                return ""
        if self._cell_type == "inlineStr":
            return "".join(self._inline)
        return value


_WORKSHEET_PART = re.compile(r"xl/worksheets/sheet(\d+)\.xml")


def _normalize_target(target: str) -> str:
    normalized = target.lstrip("/")
    return normalized if normalized.startswith("xl/") else f"xl/{normalized}"


def _sheet_parts(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    workbook = _WorkbookSheets()
    parse_entry(archive, "xl/workbook.xml", workbook, "XLSX")
    targets, _ = relationships(archive, "xl/_rels/workbook.xml.rels", "XLSX")
    sheets = [
        (name, _normalize_target(targets[rel_id]))
        for name, rel_id in workbook.sheets
        if rel_id in targets
    ]
    if sheets:
        return sheets
    numbered = sorted(
        (int(match.group(1)), part)
        for part in archive.namelist()
        if (match := _WORKSHEET_PART.fullmatch(part))
    )
    return [(f"Sheet {index}", part) for index, (_, part) in enumerate(numbered, 1)]


def xlsx_text(data: bytes, max_rows: int) -> str:
    """Textual cells of an .xlsx, read row by row until `max_rows` rows with
    text have been found."""
    archive = open_archive(data, "XLSX")
    blocks: list[str] = []
    rows_written = 0
    with archive:
        shared = _SharedStrings()
        try:
            archive.getinfo("xl/sharedStrings.xml")
        except KeyError:
            pass
        else:
            parse_entry(archive, "xl/sharedStrings.xml", shared, "XLSX")
        for name, part in _sheet_parts(archive):
            if rows_written >= max_rows:
                break
            rows = _SheetRows(shared.strings, max_rows - rows_written)
            parse_entry(archive, part, rows, "XLSX")
            if rows.lines:
                rows_written += len(rows.lines)
                blocks.append(f"Sheet: {name}\n" + "\n".join(rows.lines))
    return "\n\n".join(blocks).strip()


def calamine_text(data: bytes, max_rows: int) -> str:
    """Textual cells of a workbook calamine reads (.xls, .xlsb, .ods), up to
    `max_rows` rows, sheet names included."""
    workbook = CalamineWorkbook.from_filelike(io.BytesIO(data))
    blocks: list[str] = []
    rows_written = 0
    for name in workbook.sheet_names:
        if rows_written >= max_rows:
            break
        lines = [f"Sheet: {name}"]
        rows_written += 1
        try:
            rows = workbook.get_sheet_by_name(name).iter_rows()
        except CalamineError as error:
            logger.warning("Failed to read sheet %r: %s", name, error)
            rows = iter(())
        for row in rows:
            if rows_written >= max_rows:
                break
            cells = [str(value).strip() for value in row]
            textual = [cell for cell in cells if is_textual_cell(cell)]
            if textual:
                lines.append("\t".join(textual))
                rows_written += 1
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks).strip()


def spreadsheet_text(data: bytes, canonical_mime: str, max_rows: int) -> str:
    if canonical_mime == mime.CSV:
        return data.decode("utf-8", errors="replace")
    if canonical_mime == mime.XLSX:
        return xlsx_text(data, max_rows)
    try:
        # calamine tells .xls, .xlsb and .ods apart by their content.
        return calamine_text(data, max_rows)
    except CalamineError as error:
        logger.warning("Failed to read spreadsheet (%s): %s", canonical_mime, error)
        return ""
