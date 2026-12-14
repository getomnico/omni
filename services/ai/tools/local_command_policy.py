"""Whether a command matches a prefix the user always allows in a folder.

Repeats desktop/src/local/command-policy.ts. The workspace only uses it to skip
its own approval card; the desktop app decides for itself and asks on the
device when it disagrees.
"""

from __future__ import annotations

import re

SHELL_SYNTAX = re.compile(r"[|&;<>()`$\\\n\r%^!]")

ELEVATORS = frozenset({"sudo", "doas", "su", "pkexec", "runas", "gsudo"})

LAUNCHERS = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "fish",
        "dash",
        "ksh",
        "csh",
        "tcsh",
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "python",
        "python3",
        "py",
        "node",
        "deno",
        "bun",
        "ruby",
        "perl",
        "php",
        "env",
        "xargs",
        "eval",
        "exec",
        "command",
        "nohup",
        "timeout",
        "time",
        "nice",
        "watch",
        "npx",
        "bunx",
        "pnpx",
        "start",
        "open",
        "xdg-open",
    }
)

MAX_PREFIX_WORDS = 3
MAX_PREFIX_CHARS = 200
_PLAIN_WORD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+-]*(:[A-Za-z0-9_+-]+)*$")


def _words(command: str) -> list[str]:
    return command.split()


def _base_name(word: str) -> str:
    return re.split(r"[\\/]", word)[-1].replace('"', "").replace("'", "").lower()


def _refused(command: str) -> bool:
    if SHELL_SYNTAX.search(command):
        return True
    words = _words(command)
    return not words or any(_base_name(word) in ELEVATORS for word in words)


def _suggest_prefix(command: str) -> str | None:
    if _refused(command):
        return None
    prefix: list[str] = []
    for word in _words(command):
        if not _PLAIN_WORD.match(word):
            break
        prefix.append(word)
        if len(prefix) == MAX_PREFIX_WORDS:
            break
    if not prefix:
        return None
    if len(prefix) == 1 and _base_name(prefix[0]) in LAUNCHERS:
        return None
    text = " ".join(prefix)
    return text if len(text) <= MAX_PREFIX_CHARS else None


def matches_prefix(command: str, prefix: str) -> bool:
    if _refused(command) or _suggest_prefix(prefix) != prefix:
        return False
    have = _words(command)
    want = _words(prefix)
    return len(have) >= len(want) and have[: len(want)] == want


def is_always_allowed(command: str, prefixes: list[str]) -> bool:
    return any(matches_prefix(command, prefix) for prefix in prefixes)
