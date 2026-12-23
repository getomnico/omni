import logging
import re

from bs4 import Tag
from markdownify import MarkdownConverter

logger = logging.getLogger(__name__)


class _IndexingConverter(MarkdownConverter):
    """Markdown without escapes and with images reduced to their alt text: the
    output is indexed, and image URLs (often data: URIs or tracking pixels in
    mail) are noise there."""

    def convert_img(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        alt = el.attrs.get("alt")
        return alt.strip() if isinstance(alt, str) else ""


_CONVERTER = _IndexingConverter(
    heading_style="ATX",
    escape_asterisks=False,
    escape_underscores=False,
    escape_misc=False,
)


def html_to_markdown(html: str) -> str:
    try:
        markdown = _CONVERTER.convert(html)
    # Mail and web markup is untrusted; deeply nested or broken markup makes
    # the converter fail in many ways (RecursionError among them), and the
    # tag-strip below still yields indexable text.
    except Exception as error:
        logger.warning(
            "HTML to Markdown conversion failed (%s), falling back to tag-strip",
            error,
        )
        return strip_html_tags(html)
    if not markdown.strip():
        return strip_html_tags(html)
    return markdown.strip()


_TAG = re.compile(r"<([^>]*)(?:>|\Z)")
_ENTITIES = (
    ("&nbsp;", " "),
    ("&amp;", "&"),
    ("&lt;", "<"),
    ("&gt;", ">"),
    ("&quot;", '"'),
    ("&#39;", "'"),
    ("&apos;", "'"),
)


def strip_html_tags(html: str) -> str:
    """Best-effort fallback: drops tags and script and style content, decodes
    the most common entities and collapses whitespace. Not pretty, but always
    indexable text."""
    parts: list[str] = []
    position = 0
    in_script_or_style = False
    for match in _TAG.finditer(html):
        if not in_script_or_style:
            parts.append(html[position : match.start()])
        tag = match.group(1).lower()
        if tag.startswith(("script", "style")):
            in_script_or_style = True
        elif tag.startswith(("/script", "/style")):
            in_script_or_style = False
        position = match.end()
    if not in_script_or_style:
        parts.append(html[position:])
    text = "".join(parts)
    for entity, replacement in _ENTITIES:
        text = text.replace(entity, replacement)
    return " ".join(text.split())
