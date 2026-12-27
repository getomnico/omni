"""Text of legacy PowerPoint (.ppt) files, read from the records of the
"PowerPoint Document" stream inside the OLE compound file. Text in shapes and
text boxes (organisation charts, diagrams) is included, which `catppt` misses."""

import io
import struct

import olefile

from .errors import ExtractionError
from .text import is_control

OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_POWERPOINT_STREAM = "PowerPoint Document"
_RT_MAIN_MASTER = 0x03F8
_RT_SLIDE_LIST_WITH_TEXT = 0x0FF0
_RT_TEXT_CHARS_ATOM = 0x0FA0
_RT_TEXT_BYTES_ATOM = 0x0FA8
_CONTAINER_VERSION = 0xF
# SlideListWithText instance holding the masters' placeholder prompts.
_MASTER_LIST_INSTANCE = 1
_MAX_RECORD_DEPTH = 32
_RECORD_HEADER = struct.Struct("<HHI")


def read_ole_stream(data: bytes, name: str) -> bytes:
    if not data.startswith(OLE_SIGNATURE):
        raise ExtractionError("not an OLE compound file")
    try:
        with olefile.OleFileIO(io.BytesIO(data)) as ole:
            if not ole.exists(name):
                raise ExtractionError(f"compound file has no '{name}' stream")
            return ole.openstream(name).read()
    # olefile reports damaged files with whatever its parsing runs into.
    except (OSError, ValueError, IndexError, EOFError, struct.error) as error:
        raise ExtractionError(f"Failed to read compound file: {error}") from error


def ppt_text(data: bytes) -> str:
    stream = read_ole_stream(data, _POWERPOINT_STREAM)
    blocks: list[str] = []
    collect_text_records(memoryview(stream), 0, blocks)
    lines: list[str] = []
    for block in blocks:
        # Some writers store a placeholder's text both in the slide list and
        # in the shape; keep one copy.
        if not lines or lines[-1] != block:
            lines.append(block)
    return "\n".join(lines)


def collect_text_records(data: memoryview, depth: int, out: list[str]) -> None:
    position = 0
    while position + _RECORD_HEADER.size <= len(data):
        version_instance, record_type, length = _RECORD_HEADER.unpack_from(
            data, position
        )
        body_start = position + _RECORD_HEADER.size
        body_end = body_start + length
        if body_end > len(data):
            break
        body = data[body_start:body_end]
        version = version_instance & 0x000F
        instance = version_instance >> 4
        if record_type == _RT_TEXT_CHARS_ATOM:
            even = len(body) - len(body) % 2
            _push_text_block(out, bytes(body[:even]).decode("utf-16-le", "replace"))
        elif record_type == _RT_TEXT_BYTES_ATOM:
            _push_text_block(out, bytes(body).decode("latin-1"))
        elif record_type == _RT_MAIN_MASTER or (
            record_type == _RT_SLIDE_LIST_WITH_TEXT
            and instance == _MASTER_LIST_INSTANCE
        ):
            # Masters hold placeholder prompts ("Click to edit"), not content.
            pass
        elif version == _CONTAINER_VERSION and depth < _MAX_RECORD_DEPTH:
            collect_text_records(body, depth + 1, out)
        position = body_end


def _push_text_block(out: list[str], raw: str) -> None:
    # PowerPoint ends paragraphs with CR and breaks lines with VT.
    chars = []
    for char in raw:
        if char in "\r\x0b\n":
            chars.append("\n")
        elif char == "\t" or not is_control(char):
            chars.append(char)
    text = "".join(chars).strip()
    if any(char.isalnum() for char in text):
        out.append(text)
