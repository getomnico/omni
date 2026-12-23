"""Plain text of RTF documents: control words and the destinations without
body text are dropped, `\\'hh` (Windows-1252) and `\\uN` escapes decoded."""

import re
from dataclasses import dataclass, replace

from .errors import ExtractionError
from .text import collapse_blank_lines

# Destinations that hold no body text.
_SKIPPED_DESTINATIONS = frozenset(
    {
        b"fonttbl",
        b"colortbl",
        b"stylesheet",
        b"info",
        b"pict",
        b"object",
        b"objdata",
        b"themedata",
        b"colorschememapping",
        b"datastore",
        b"latentstyles",
        b"listtable",
        b"listoverridetable",
        b"rsidtbl",
        b"generator",
        b"xmlnstbl",
        b"fldinst",
        b"filetbl",
        b"revtbl",
    }
)
_SYMBOLS = {
    b"par": "\n",
    b"line": "\n",
    b"sect": "\n",
    b"page": "\n",
    b"row": "\n",
    b"tab": "\t",
    b"cell": "\t",
    b"emdash": "\u2014",
    b"endash": "\u2013",
    b"bullet": "\u2022",
    b"lquote": "\u2018",
    b"rquote": "\u2019",
    b"ldblquote": "\u201c",
    b"rdblquote": "\u201d",
}
_CONTROL_SYMBOLS = {b"~": " ", b"_": "-", b"\n": "\n", b"\r": "\n"}

_TOKEN = re.compile(
    rb"\\([a-zA-Z]+)(-?[0-9]*) ?"  # control word, its parameter and delimiter
    rb"|\\'(.{0,2})"  # byte in the document's code page
    rb"|\\(.)"  # control symbol
    rb"|\\\Z"
    rb"|([{}])"
    rb"|[\r\n]+"
    rb"|([^\\{}\r\n]+)",
    re.DOTALL,
)

_HEX_BYTE = re.compile(rb"[0-9a-fA-F]{2}")

# Windows-1252 differs from Latin-1 in 0x80-0x9F; its unassigned bytes there
# are kept as the C1 control characters Latin-1 gives them.
_WINDOWS_1252_C1 = str.maketrans(
    {
        0x80 + index: char
        for index, char in enumerate(
            "\u20ac\x81\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039"
            "\u0152\x8d\u017d\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014"
            "\u02dc\u2122\u0161\u203a\u0153\x9d\u017e\u0178"
        )
    }
)


def _windows_1252(data: bytes) -> str:
    return data.decode("latin-1").translate(_WINDOWS_1252_C1)


@dataclass(frozen=True)
class _Group:
    skip: bool = False
    # Fallback characters that follow a \uN escape.
    unicode_skip: int = 1


def rtf_text(data: bytes) -> str:
    if not data.startswith(b"{\\rtf"):
        raise ExtractionError("Not an RTF document")

    out: list[str] = []
    stack: list[_Group] = []
    group = _Group()
    # Fallback characters still to drop after a \uN escape.
    pending_skip = 0

    def emit_bytes(chunk: bytes) -> None:
        nonlocal pending_skip
        dropped = min(pending_skip, len(chunk))
        pending_skip -= dropped
        if not group.skip and dropped < len(chunk):
            out.append(_windows_1252(chunk[dropped:]))

    for match in _TOKEN.finditer(data):
        word, parameter, hex_byte, symbol, brace, text = match.groups()
        if word is not None:
            if word in _SYMBOLS:
                if not group.skip:
                    out.append(_SYMBOLS[word])
            elif word == b"u":
                code = _parameter(parameter)
                if code is not None:
                    code = code + 65536 if code < 0 else code
                    if not group.skip and 0 <= code <= 0x10FFFF:
                        out.append(chr(code))
                    pending_skip = group.unicode_skip
            elif word == b"uc":
                count = _parameter(parameter)
                group = replace(
                    group, unicode_skip=count if count is not None and count >= 0 else 1
                )
            elif word in _SKIPPED_DESTINATIONS:
                group = replace(group, skip=True)
        elif hex_byte is not None:
            if _HEX_BYTE.fullmatch(hex_byte):
                emit_bytes(bytes((int(hex_byte, 16),)))
        elif symbol is not None:
            if symbol == b"*":
                group = replace(group, skip=True)
            elif symbol in (b"\\", b"{", b"}"):
                emit_bytes(symbol)
            elif symbol in _CONTROL_SYMBOLS and not group.skip:
                out.append(_CONTROL_SYMBOLS[symbol])
        elif brace == b"{":
            stack.append(group)
        elif brace == b"}":
            if stack:
                group = stack.pop()
            pending_skip = 0
        elif text is not None:
            emit_bytes(text)
        elif match.group(0) == b"\\":
            break

    # Characters outside the Basic Multilingual Plane come as two \uN escapes,
    # one per UTF-16 surrogate; joining them here makes the character whole.
    joined = "".join(out).encode("utf-16-le", "surrogatepass")
    return collapse_blank_lines(joined.decode("utf-16-le", "replace"))


def _parameter(raw: bytes) -> int | None:
    """A control word's numeric parameter, a signed 16- or 32-bit integer."""
    if not raw or raw == b"-":
        return None
    value = int(raw)
    return value if -(2**31) <= value < 2**31 else None
