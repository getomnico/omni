"""Helpers shared by the format readers."""

import subprocess
import time
import unicodedata
from collections.abc import Mapping, Sequence

from .errors import ToolFailed, ToolMissing, ToolTimeout


def decode_text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def alphanumeric_count(text: str) -> int:
    return sum(1 for char in text if char.isalnum())


def is_control(char: str) -> bool:
    return unicodedata.category(char) == "Cc"


def collapse_blank_lines(text: str) -> str:
    """Trims trailing spaces per line and keeps at most one blank line in a row."""
    lines: list[str] = []
    blank_run = 0
    for line in text.split("\n"):
        line = line.rstrip()
        if not line.strip():
            blank_run += 1
            if blank_run > 1:
                continue
        else:
            blank_run = 0
        lines.append(line)
    return "\n".join(lines).strip()


def plain_text_content(data: bytes) -> str | None:
    """The content of a file whose declared format did not parse but whose
    bytes are plain UTF-8 text, e.g. a text file saved as .docx."""
    if b"\0" in data:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    control = sum(1 for char in text if is_control(char) and char not in "\n\r\t")
    stripped = text.strip()
    if not stripped or control * 50 > len(text):
        return None
    return stripped


def run_tool(
    args: Sequence[str],
    *,
    deadline: float,
    stdin: bytes | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Runs a program to completion and returns its standard output. Raises a
    `ToolError` when it is missing, exits with an error or passes `deadline`
    (a `time.monotonic()` value)."""
    program = args[0]
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ToolTimeout(f"{program} exceeded its time budget")
    try:
        completed = subprocess.run(
            args,
            input=stdin,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            timeout=remaining,
            env=env,
            check=False,
        )
    except FileNotFoundError as error:
        raise ToolMissing(f"{program} is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise ToolTimeout(f"{program} exceeded its time budget") from error
    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ToolFailed(f"{program} exited with {completed.returncode}: {stderr}")
    return completed.stdout.decode("utf-8", errors="replace")
