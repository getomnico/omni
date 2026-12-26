"""Legacy Word (.doc) files, read with catdoc, which also reads RTF and plain
text saved as .doc."""

import logging
import tempfile
import time
from pathlib import Path

from .errors import ToolFailed
from .text import run_tool

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 120.0


def legacy_word_text(data: bytes) -> str:
    """Files catdoc cannot parse yield no text; a missing catdoc or a timeout
    is an error."""
    with tempfile.TemporaryDirectory(prefix="omni-extract-") as workdir:
        path = Path(workdir) / "input.doc"
        path.write_bytes(data)
        try:
            # -w: no line wrapping, so paragraphs stay on one line.
            text = run_tool(
                ["catdoc", "-d", "utf-8", "-w", str(path)],
                deadline=time.monotonic() + _TIMEOUT_SECONDS,
            )
        except ToolFailed as error:
            logger.warning("catdoc could not read the file: %s", error)
            return ""
    return text.strip()
