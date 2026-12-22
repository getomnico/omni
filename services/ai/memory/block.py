"""Render the always-loaded memory block a chat sees on its first turn.

`build_memory_block` produces the text inside the untrusted-memory fence, and
`fence_memory` adds the fence when the text goes to the model.
"""

from datetime import UTC

from .types import Memory, MemoryScope

# About 2,500 tokens at four characters per token.
BLOCK_MAX_CHARS = 10_000

# Room for the "and N more" line and the blank lines between sections.
_RESERVED_CHARS = 64

NOTHING_SAVED = "Nothing is saved yet."

_TOOLSET_HINT = (
    "To read a note, look for one that is not listed, or delete an entry, load the "
    'memory toolset (load_tool_set with toolset "memory"), then call search_memory '
    "or delete_memory."
)


def fence_memory(text: str) -> str:
    """Wrap memory text for the model as untrusted content.

    Memories can hold text from any connector, so they are treated as written by
    an attacker. With angle brackets escaped, none of it can close the fence or
    pass for a <sent_at> or other tag of ours. `&` is left alone so that an
    entry the model reads and saves again keeps its text.
    """
    safe = text.replace("<", "&lt;").replace(">", "&gt;")
    return f"<untrusted-memory>\n{safe}\n</untrusted-memory>"


def describe_expiry(entry: Memory) -> list[str]:
    """When the entry stops being true. A chat can outlive an entry in its block."""
    if entry.expires_at is None:
        return []
    return [f"expires {entry.expires_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC"]


def _core_line(entry: Memory) -> str:
    # One line per entry, so content cannot pose as another entry or a header.
    content = " ".join(entry.content.split())
    details = ", ".join([f"id {entry.id}", *describe_expiry(entry)])
    return f"- {entry.subject} [{details}]: {content}"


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
        header = "Notes, subjects only, most recently used first:"
        used = (
            sum(len(s) + 2 for s in sections)
            + len(header)
            + len(_TOOLSET_HINT)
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

    sections.append(_TOOLSET_HINT)
    return "\n\n".join(sections)
