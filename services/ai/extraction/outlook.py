"""Outlook messages (.msg) as Markdown, with the text of their attachments.

A .msg file is an OLE compound file holding MAPI properties: variable-size
values in `__substg1.0_<id><type>` streams, fixed-size ones in a
`__properties_version1.0` stream, and recipients, attachments and embedded
messages in sub-storages ([MS-OXMSG]).
"""

import codecs
import io
import logging
import struct
from datetime import UTC, datetime, timedelta

import olefile

from .errors import ExtractionError
from .html import html_to_markdown
from .mail import (
    MAX_EMBEDDED_MESSAGE_DEPTH,
    AttachmentExtractor,
    attachment_section,
    format_person,
    message_heading,
)
from .rtf import rtf_text

logger = logging.getLogger(__name__)

_SUBJECT = 0x0037
_CLIENT_SUBMIT_TIME = 0x0039
_SENT_REPRESENTING_NAME = 0x0042
_SENDER_NAME = 0x0C1A
_SENDER_EMAIL = 0x0C1F
_RECIPIENT_TYPE = 0x0C15
_DISPLAY_CC = 0x0E03
_DISPLAY_TO = 0x0E04
_DELIVERY_TIME = 0x0E06
_BODY = 0x1000
_RTF_COMPRESSED = 0x1009
_HTML = 0x1013
_DISPLAY_NAME = 0x3001
_EMAIL_ADDRESS = 0x3003
_ATTACH_DATA = 0x3701
_ATTACH_FILENAME = 0x3704
_ATTACH_METHOD = 0x3705
_ATTACH_LONG_FILENAME = 0x3707
_ATTACH_MIME_TAG = 0x370E
_SMTP_ADDRESS = 0x39FE
_INTERNET_CODEPAGE = 0x3FDE
_MESSAGE_CODEPAGE = 0x3FFD
_SENDER_SMTP_ADDRESS = 0x5D01

_PT_UNICODE = 0x001F
_PT_STRING8 = 0x001E
_PT_BINARY = 0x0102
_PT_OBJECT = 0x000D

_RECIPIENT_TO = 1
_RECIPIENT_CC = 2
_ATTACH_EMBEDDED_MESSAGE = 5

_PROPERTIES = "__properties_version1.0"
_PROPERTY_ENTRY = struct.Struct("<IIQ")
# Size of the properties stream header in front of the entries.
_TOP_LEVEL_HEADER = 32
_EMBEDDED_HEADER = 24
_CHILD_HEADER = 8

_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)
_CODEPAGES = {
    1200: "utf-16-le",
    20127: "ascii",
    65001: "utf-8",
    50220: "iso2022_jp",
    51932: "euc_jp",
    54936: "gb18030",
    **{28590 + n: f"iso8859-{n}" for n in range(1, 10)},
    28605: "iso8859-15",
}


def _codec(codepage: int | None) -> str:
    if codepage is None:
        return "cp1252"
    name = _CODEPAGES.get(codepage, f"cp{codepage}")
    try:
        codecs.lookup(name)
    except LookupError:
        return "cp1252"
    return name


class _Storage:
    """One message, recipient or attachment storage of a .msg file."""

    def __init__(
        self,
        ole: olefile.OleFileIO,
        path: list[str],
        header_size: int,
        codepage: int | None,
    ):
        self.ole = ole
        self.path = path
        fixed = self._read(_PROPERTIES)
        self._fixed: dict[int, int] = {}
        if fixed is not None:
            for offset in range(header_size, len(fixed) - _PROPERTY_ENTRY.size + 1, 16):
                tag, _flags, value = _PROPERTY_ENTRY.unpack_from(fixed, offset)
                self._fixed[tag >> 16] = value
        own_codepage = self.integer(_MESSAGE_CODEPAGE) or self.integer(
            _INTERNET_CODEPAGE
        )
        self.codepage = own_codepage or codepage

    def _read(self, name: str) -> bytes | None:
        path = [*self.path, name]
        if self.ole.get_type(path) != olefile.STGTY_STREAM:
            return None
        return self.ole.openstream(path).read()

    def has_storage(self, name: str) -> bool:
        return self.ole.get_type([*self.path, name]) == olefile.STGTY_STORAGE

    def integer(self, prop: int) -> int | None:
        value = self._fixed.get(prop)
        return None if value is None else value & 0xFFFFFFFF

    def time(self, prop: int) -> datetime | None:
        value = self._fixed.get(prop)
        if not value:
            return None
        try:
            return _FILETIME_EPOCH + timedelta(microseconds=value // 10)
        except OverflowError:
            return None

    def string(self, prop: int) -> str | None:
        raw = self._read(f"__substg1.0_{prop:04X}{_PT_UNICODE:04X}")
        if raw is not None:
            text = raw.decode("utf-16-le", errors="replace")
        else:
            raw = self._read(f"__substg1.0_{prop:04X}{_PT_STRING8:04X}")
            if raw is None:
                return None
            text = raw.decode(_codec(self.codepage), errors="replace")
        return text.rstrip("\0").strip() or None

    def binary(self, prop: int) -> bytes | None:
        return self._read(f"__substg1.0_{prop:04X}{_PT_BINARY:04X}")

    def children(self, prefix: str) -> list[list[str]]:
        depth = len(self.path) + 1
        return sorted(
            entry
            for entry in self.ole.listdir(streams=False, storages=True)
            if len(entry) == depth
            and entry[:-1] == self.path
            and entry[-1].startswith(prefix)
        )


def msg_markdown(
    data: bytes, extract_attachment: AttachmentExtractor, depth: int = 0
) -> str:
    try:
        with olefile.OleFileIO(io.BytesIO(data)) as ole:
            message = _Storage(ole, [], _TOP_LEVEL_HEADER, None)
            return _message_markdown(message, depth, extract_attachment).strip()
    # olefile reports damaged files with whatever its parsing runs into.
    except (OSError, ValueError, IndexError, EOFError, struct.error) as error:
        raise ExtractionError(f"Failed to parse MSG file: {error}") from error


def _sender(message: _Storage) -> str:
    name = message.string(_SENDER_NAME) or message.string(_SENT_REPRESENTING_NAME)
    email = message.string(_SENDER_SMTP_ADDRESS)
    if email is None:
        # Senders inside an Exchange organisation have X.500 addresses here.
        address = message.string(_SENDER_EMAIL)
        email = address if address is not None and "@" in address else None
    return format_person(name, email)


def _recipients(message: _Storage) -> tuple[str, str]:
    to: list[str] = []
    cc: list[str] = []
    for path in message.children("__recip_version1.0_#"):
        recipient = _Storage(message.ole, path, _CHILD_HEADER, message.codepage)
        address = recipient.string(_SMTP_ADDRESS) or recipient.string(_EMAIL_ADDRESS)
        person = format_person(
            recipient.string(_DISPLAY_NAME),
            address if address is not None and "@" in address else None,
        )
        kind = recipient.integer(_RECIPIENT_TYPE)
        if person and kind == _RECIPIENT_TO:
            to.append(person)
        elif person and kind == _RECIPIENT_CC:
            cc.append(person)
    return (
        ", ".join(to) or message.string(_DISPLAY_TO) or "",
        ", ".join(cc) or message.string(_DISPLAY_CC) or "",
    )


def _body(message: _Storage) -> str:
    """Plain text, else HTML as Markdown, else the RTF body Outlook often
    stores alone."""
    if body := message.string(_BODY):
        return body
    html = message.string(_HTML)
    if html is None and (raw := message.binary(_HTML)) is not None:
        html = raw.decode(_codec(message.integer(_INTERNET_CODEPAGE)), errors="replace")
    if html and html.strip():
        return html_to_markdown(html)
    compressed = message.binary(_RTF_COMPRESSED)
    if compressed is None:
        return ""
    try:
        return rtf_text(decompress_rtf(compressed))
    except ExtractionError as error:
        logger.warning("Failed to read the RTF body of a .msg: %s", error)
        return ""


def _message_markdown(
    message: _Storage, depth: int, extract_attachment: AttachmentExtractor
) -> str:
    to, cc = _recipients(message)
    sent = message.time(_DELIVERY_TIME) or message.time(_CLIENT_SUBMIT_TIME)
    markdown = message_heading(
        subject=message.string(_SUBJECT),
        sender=_sender(message),
        to=to,
        cc=cc,
        date=sent.isoformat() if sent is not None else None,
    )
    markdown += _body(message)

    for path in message.children("__attach_version1.0_#"):
        attachment = _Storage(message.ole, path, _CHILD_HEADER, message.codepage)
        name = (
            attachment.string(_ATTACH_LONG_FILENAME)
            or attachment.string(_ATTACH_FILENAME)
            or attachment.string(_DISPLAY_NAME)
        )
        embedded = f"__substg1.0_{_ATTACH_DATA:04X}{_PT_OBJECT:04X}"
        text: str | None = None
        if attachment.integer(_ATTACH_METHOD) == _ATTACH_EMBEDDED_MESSAGE:
            if depth < MAX_EMBEDDED_MESSAGE_DEPTH and attachment.has_storage(embedded):
                nested = _Storage(
                    message.ole, [*path, embedded], _EMBEDDED_HEADER, message.codepage
                )
                text = _message_markdown(nested, depth + 1, extract_attachment)
        elif (payload := attachment.binary(_ATTACH_DATA)) is not None:
            declared = attachment.string(_ATTACH_MIME_TAG) or ""
            text = extract_attachment(payload, declared, name, depth)
        markdown += attachment_section(name, text)
    return markdown


# The dictionary compressed RTF starts with ([MS-OXRTFCP] 2.1.3.1.1).
_RTF_DICTIONARY_START = (
    b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss "
    b"\\fmodern \\fscript \\fdecor MS Sans SerifSymbolArialTimes New RomanCourier"
    b"{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx"
)
_RTF_HEADER = struct.Struct("<IIII")
_COMPRESSED = 0x75465A4C  # "LZFu"
_UNCOMPRESSED = 0x414C454D  # "MELA"


def decompress_rtf(data: bytes) -> bytes:
    """Decompresses an RTF body stored by Outlook ([MS-OXRTFCP])."""
    if len(data) < _RTF_HEADER.size:
        raise ExtractionError("compressed RTF is truncated")
    compressed_size, raw_size, kind, _crc = _RTF_HEADER.unpack_from(data)
    if kind == _UNCOMPRESSED:
        return data[_RTF_HEADER.size : _RTF_HEADER.size + raw_size]
    if kind != _COMPRESSED:
        raise ExtractionError("unknown compressed RTF format")

    dictionary = bytearray(4096)
    dictionary[: len(_RTF_DICTIONARY_START)] = _RTF_DICTIONARY_START
    write = len(_RTF_DICTIONARY_START)
    out = bytearray()
    position = _RTF_HEADER.size
    end = min(len(data), compressed_size + 4)
    while position < end:
        control = data[position]
        position += 1
        for bit in range(8):
            if position >= end:
                break
            if not control & (1 << bit):
                byte = data[position]
                position += 1
                out.append(byte)
                dictionary[write] = byte
                write = (write + 1) % 4096
                continue
            if position + 2 > end:
                break
            token = (data[position] << 8) | data[position + 1]
            position += 2
            offset, length = token >> 4, (token & 0xF) + 2
            # A reference to the write position itself marks the end.
            if offset == write:
                return bytes(out)
            for index in range(length):
                byte = dictionary[(offset + index) % 4096]
                out.append(byte)
                dictionary[write] = byte
                write = (write + 1) % 4096
    return bytes(out)
