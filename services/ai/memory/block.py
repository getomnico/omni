"""Render the always-loaded memory block a chat sees on its first turn.

The caller wraps the result in the untrusted-memory fence; this module only
produces the text inside it.
"""

from .types import Memory, MemoryScope

# About 2,500 tokens at four characters per token.
BLOCK_MAX_CHARS = 10_000

# Room for the "and N more" line and the blank lines between sections.
_RESERVED_CHARS = 64

_SEARCH_HINT = (
    "Notes are listed by subject only. Call search_memory to read a note, "
    "or to look for one that is not listed."
)


def _core_line(entry: Memory) -> str:
    # One line per entry, so content cannot pose as another entry or a header.
    content = " ".join(entry.content.split())
    return f"- {entry.subject} [id {entry.id}]: {content}"


def _note_line(entry: Memory) -> str:
    if entry.location.scope == MemoryScope.PROJECT:
        return f"- {entry.subject} (this project)"
    return f"- {entry.subject}"


def build_memory_block(
    core: list[Memory],
    notes: list[Memory],
    total_notes: int,
    max_chars: int = BLOCK_MAX_CHARS,
) -> str | None:
    """Core entries in full, then as many note subjects as fit.

    `notes` is ordered most recently used first, and `total_notes` counts every
    note in scope, including those not passed in. Core entries are never cut.
    Their caps keep one location's core well within the budget, but a project
    chat with both locations near their caps can go slightly over it, leaving
    no room for note subjects.
    """
    if not core and total_notes == 0:
        return None

    sections: list[str] = []
    user_core = [m for m in core if m.location.scope == MemoryScope.USER]
    project_core = [m for m in core if m.location.scope == MemoryScope.PROJECT]
    if user_core:
        sections.append(
            "\n".join(
                ["Always remembered about the user:", *map(_core_line, user_core)]
            )
        )
    if project_core:
        sections.append(
            "\n".join(
                ["Always remembered for this project:", *map(_core_line, project_core)]
            )
        )

    if total_notes > 0:
        header = "Notes, most recently used first:"
        used = (
            sum(len(s) + 2 for s in sections)
            + len(header)
            + len(_SEARCH_HINT)
            + _RESERVED_CHARS
        )
        lines: list[str] = []
        for note in notes:
            line = _note_line(note)
            if used + len(line) + 1 > max_chars:
                break
            lines.append(line)
            used += len(line) + 1
        hidden = total_notes - len(lines)
        if hidden > 0:
            lines.append(f"- and {hidden} more")
        sections.append("\n".join([header, *lines]))
        sections.append(_SEARCH_HINT)

    return "\n\n".join(sections)
