"""Emails (.eml) as Markdown, with the text of their attachments."""

import logging
from collections.abc import Callable, Iterator
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import cast

from .html import html_to_markdown

logger = logging.getLogger(__name__)

# Messages attached to messages are rendered this deep; deeper ones are dropped.
MAX_EMBEDDED_MESSAGE_DEPTH = 3

# Turns one attached file (bytes, declared MIME type, filename) into text, or
# None when it has none. The depth is that of the message carrying it.
AttachmentExtractor = Callable[[bytes, str, str | None, int], str | None]

_BODY_TYPES = frozenset({"text/plain", "text/html"})


def eml_markdown(
    data: bytes, extract_attachment: AttachmentExtractor, depth: int = 0
) -> str:
    message = cast(EmailMessage, BytesParser(policy=policy.default).parsebytes(data))
    return _message_markdown(message, depth, extract_attachment).strip()


def looks_like_mail(data: bytes) -> bool:
    """Whether the bytes start with an RFC 822 header block naming a sender
    and a subject or date, i.e. a saved email."""
    head = data[: 64 * 1024].decode("utf-8", errors="replace").replace("\r\n", "\n")
    headers, separator, _ = head.partition("\n\n")
    if not separator:
        return False
    names: set[str] = set()
    for line in headers.split("\n"):
        if line.startswith((" ", "\t")):
            continue
        name, colon, _ = line.partition(":")
        if (
            not colon
            or not name
            or not all(c.isascii() and (c.isalnum() or c == "-") for c in name)
        ):
            return False
        names.add(name.lower())
    return "from" in names and ("subject" in names or "date" in names)


def message_heading(
    subject: str | None,
    sender: str,
    to: str,
    cc: str,
    date: str | None,
) -> str:
    lines = [f"# {subject or '(no subject)'}", ""]
    if sender:
        lines.append(f"**From:** {sender}")
    if to:
        lines.append(f"**To:** {to}")
    if cc:
        lines.append(f"**Cc:** {cc}")
    if date:
        lines.append(f"**Date:** {date}")
    lines += ["", "---", "", ""]
    return "\n".join(lines)


def attachment_section(name: str | None, text: str | None) -> str:
    if text is None or not text.strip():
        return ""
    return f"\n\n[Attachment: {name or 'unnamed'}]\n{text.strip()}"


# Malformed headers can trip the header parser; their raw value still reads.
_HEADER_ERRORS = (ValueError, IndexError, TypeError, AttributeError)


def _raw_header(message: EmailMessage, name: str) -> str | None:
    return next(
        (str(value) for key, value in message.raw_items() if key.lower() == name),
        None,
    )


def _header(message: EmailMessage, name: str) -> str | None:
    try:
        value = message[name]
    except _HEADER_ERRORS:
        return _raw_header(message, name)
    return None if value is None else str(value)


def format_person(name: str | None, email: str | None) -> str:
    if name and email and name != email:
        return f"{name} <{email}>"
    return email or name or ""


def _addresses(message: EmailMessage, name: str) -> str:
    try:
        header = message[name]
        addresses = getattr(header, "addresses", None) if header is not None else None
    except _HEADER_ERRORS:
        addresses = None
    if addresses is None:
        return _header(message, name) or ""
    people = (format_person(a.display_name, a.addr_spec) for a in addresses)
    return ", ".join(person for person in people if person)


def _date(message: EmailMessage) -> str | None:
    try:
        header = message["date"]
    except _HEADER_ERRORS:
        return _raw_header(message, "date")
    if header is None:
        return None
    parsed = getattr(header, "datetime", None)
    return parsed.isoformat() if parsed is not None else str(header)


def _text_content(part: EmailMessage) -> str:
    try:
        content = part.get_content()
    # Unknown or malformed charsets; the bytes are most likely UTF-8 then.
    except (LookupError, ValueError, TypeError):
        payload = part.get_payload(decode=True)
        return (
            payload.decode("utf-8", errors="replace")
            if isinstance(payload, bytes)
            else ""
        )
    return content if isinstance(content, str) else ""


def _body(message: EmailMessage) -> tuple[EmailMessage | None, str]:
    """The body part, plain text preferred, and its text."""
    try:
        found = message.get_body(preferencelist=("plain", "html"))
    except (*_HEADER_ERRORS, KeyError):
        found = None
    if found is None:
        return None, ""
    part = cast(EmailMessage, found)
    text = _text_content(part)
    if part.get_content_type() == "text/html":
        text = html_to_markdown(text)
    return part, text


def _leaves(part: EmailMessage) -> Iterator[EmailMessage]:
    """Parts holding content, attached messages included as one part each."""
    if part.get_content_type() == "message/rfc822" or not part.is_multipart():
        yield part
        return
    for child in part.iter_parts():
        yield from _leaves(cast(EmailMessage, child))


def _is_attachment(part: EmailMessage, body: EmailMessage | None) -> bool:
    if part is body:
        return False
    if part.get_content_type() not in _BODY_TYPES:
        return True
    # Text parts are alternatives of the body unless they are files.
    return part.is_attachment() or part.get_filename() is not None


def _message_markdown(
    message: EmailMessage, depth: int, extract_attachment: AttachmentExtractor
) -> str:
    body_part, body_text = _body(message)
    markdown = message_heading(
        subject=_header(message, "subject"),
        sender=_addresses(message, "from"),
        to=_addresses(message, "to"),
        cc=_addresses(message, "cc"),
        date=_date(message),
    )
    markdown += body_text

    for part in _leaves(message):
        if not _is_attachment(part, body_part):
            continue
        name = part.get_filename()
        if part.get_content_type() == "message/rfc822":
            text = None
            if depth < MAX_EMBEDDED_MESSAGE_DEPTH:
                nested = part.get_content()
                if isinstance(nested, EmailMessage):
                    text = _message_markdown(nested, depth + 1, extract_attachment)
        else:
            payload = part.get_payload(decode=True)
            # Without a Content-Type header the type says nothing; the
            # filename decides instead.
            declared = (
                part.get_content_type()
                if part.get("content-type") is not None
                else "application/octet-stream"
            )
            text = (
                extract_attachment(payload, declared, name, depth)
                if isinstance(payload, bytes)
                else None
            )
        markdown += attachment_section(name, text)
    return markdown
