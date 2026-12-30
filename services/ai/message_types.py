"""Shared message types used at the chat API and streaming boundaries."""

from __future__ import annotations

from typing import Annotated, Literal, NotRequired, cast

from anthropic.types import ContentBlockParam, TextBlockParam
from pydantic import Field
from typing_extensions import TypedDict


class OmniUploadSource(TypedDict):
    type: Literal["omni_upload"]
    upload_id: Annotated[str, Field(min_length=1, max_length=26)]


class OmniUploadBlock(TypedDict):
    type: Literal["document", "image"]
    source: OmniUploadSource


class OmniMentionSource(TypedDict):
    type: Literal["omni_mention"]
    document_id: Annotated[str, Field(min_length=1, max_length=26)]
    title: Annotated[str, Field(min_length=1, max_length=500)]
    source_type: NotRequired[Annotated[str, Field(max_length=100)] | None]
    content_type: NotRequired[Annotated[str, Field(max_length=255)] | None]


class OmniMentionBlock(TypedDict):
    type: Literal["document"]
    source: OmniMentionSource


class OmniQuoteSource(TypedDict):
    type: Literal["omni_quote"]
    text: Annotated[str, Field(min_length=1, max_length=10_000)]


class OmniQuoteBlock(TypedDict):
    type: Literal["document"]
    source: OmniQuoteSource


class UserMessageParam(TypedDict):
    role: Literal["user"]
    content: (
        str | list[TextBlockParam | OmniUploadBlock | OmniMentionBlock | OmniQuoteBlock]
    )


# ID of a row in the `uploads` table (ULID). Aliased for self-documenting dict keys.
UploadId = str

# ID of a document in the `documents` table (ULID). Aliased for self-documenting dict keys.
DocumentId = str


def as_omni_quote(block: ContentBlockParam) -> OmniQuoteBlock | None:
    """Narrow `block` to OmniQuoteBlock: the text the user selected in the chat
    and is replying to. Returns None if not a valid quote."""
    if block.get("type") != "document":
        return None
    source = block.get("source")
    if not isinstance(source, dict) or source.get("type") != "omni_quote":
        return None
    text = source.get("text")
    if not isinstance(text, str) or not text:
        return None
    return cast(OmniQuoteBlock, block)


def quote_text_block(text: str) -> TextBlockParam:
    quoted = "\n".join(f"> {line}" for line in text.splitlines())
    return {
        "type": "text",
        "text": f"[Replying to this quote from the conversation]\n{quoted}",
    }
