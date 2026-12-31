"""Reading XML parts of ZIP-based documents (Office Open XML, OpenDocument).

Parts are parsed as they are decompressed, so a large part does not have to
fit in memory. Element names are matched as written, prefix included
(`w:p`, `text:p`), as the formats use fixed prefixes in practice.
"""

import io
import zipfile
import zlib
from xml.parsers import expat

from .errors import ExtractionError

# Declared uncompressed size of one part; larger ones are compression bombs
# rather than documents. zipfile never inflates past the declared size.
_MAX_PART_BYTES = 512 * 1024 * 1024
_CHUNK_BYTES = 1024 * 1024
_READ_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, OSError)


class XmlHandler:
    """Receives the events of a parsed XML part."""

    def start(self, name: str, attrs: dict[str, str]) -> None:
        pass

    def end(self, name: str) -> None:
        pass

    def text(self, data: str) -> None:
        pass


class StopParsing(Exception):
    """Raised by a handler that has read all it needs."""


def open_archive(data: bytes, what: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, EOFError, OSError, ValueError) as error:
        raise ExtractionError(f"Failed to read {what} as ZIP: {error}") from error


def has_entry(archive: zipfile.ZipFile, name: str) -> bool:
    try:
        archive.getinfo(name)
    except KeyError:
        return False
    return True


def _parser(handler: XmlHandler) -> expat.XMLParserType:
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartElementHandler = handler.start
    parser.EndElementHandler = handler.end
    parser.CharacterDataHandler = handler.text
    return parser


def parse_xml(data: bytes, handler: XmlHandler, what: str) -> None:
    try:
        _parser(handler).Parse(data, True)
    except StopParsing:
        pass
    except expat.ExpatError as error:
        raise ExtractionError(f"Error reading {what} XML: {error}") from error


def parse_entry(
    archive: zipfile.ZipFile, name: str, handler: XmlHandler, what: str
) -> None:
    """Parses one part with `handler`; a missing part is an error."""
    try:
        info = archive.getinfo(name)
    except KeyError as error:
        raise ExtractionError(f"{what} has no {name}") from error
    if info.file_size > _MAX_PART_BYTES:
        raise ExtractionError(
            f"{what} part {name} is too large ({info.file_size} bytes)"
        )
    parser = _parser(handler)
    try:
        with archive.open(info) as stream:
            while chunk := stream.read(_CHUNK_BYTES):
                parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except StopParsing:
        pass
    except expat.ExpatError as error:
        raise ExtractionError(f"Error reading {what} {name}: {error}") from error
    except _READ_ERRORS as error:
        raise ExtractionError(f"Failed to read {name} from {what}: {error}") from error


class _Relationships(XmlHandler):
    def __init__(self) -> None:
        self.targets: dict[str, str] = {}
        self.by_type: dict[str, str] = {}

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name.rpartition(":")[2] != "Relationship":
            return
        target = attrs.get("Target")
        if target is None:
            return
        if (rel_id := attrs.get("Id")) is not None:
            self.targets[rel_id] = target
        if (rel_type := attrs.get("Type")) is not None:
            self.by_type.setdefault(rel_type.rpartition("/")[2], target)


def relationships(
    archive: zipfile.ZipFile, name: str, what: str
) -> tuple[dict[str, str], dict[str, str]]:
    """Targets of a relationships part by id, and by the last segment of
    their type; both empty when the part is missing."""
    handler = _Relationships()
    if has_entry(archive, name):
        parse_entry(archive, name, handler, what)
    return handler.targets, handler.by_type
