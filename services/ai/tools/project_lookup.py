"""Which project a chat history or memory lookup covers.

A project's chats and memories stay inside it unless the model names the project,
which it does when the user's message is about that project.
"""

import json

from db.models import Project

PROJECT_PROPERTY: dict[str, str] = {
    "type": "string",
    "description": (
        "Name or id of one of the user's projects, to look in that project. Pass it "
        "only when the user's message is about that project or about work across "
        "projects."
    ),
}

_MAX_LISTED = 30


def find_project(projects: list[Project], reference: str) -> Project | None:
    """Match an id, or a name ignoring case. Names are unique per user."""
    wanted = reference.strip().casefold()
    return next(
        (p for p in projects if wanted in (p.id.casefold(), p.name.casefold())), None
    )


def _names(projects: list[Project]) -> str:
    listed = ", ".join(
        json.dumps(p.name, ensure_ascii=False) for p in projects[:_MAX_LISTED]
    )
    hidden = len(projects) - _MAX_LISTED
    return f"{listed} and {hidden} more" if hidden > 0 else listed


def unknown_project(reference: str, projects: list[Project]) -> str:
    quoted = json.dumps(reference, ensure_ascii=False)
    if not projects:
        return f"No project matches {quoted}: the user has no projects."
    return f"No project matches {quoted}. The user's projects: {_names(projects)}."


def left_out_note(
    projects: list[Project], current_project_id: str | None
) -> str | None:
    """Tells the model what a lookup that named no project did not cover."""
    others = [p for p in projects if p.id != current_project_id]
    if not others:
        return None
    return (
        f"Not covered: the user's other projects ({_names(others)}). If the user's "
        "message is about one of them, or about work across projects, call again "
        "with `project`."
    )


def other_project_note(name: str, *, what: str = "This is") -> str:
    quoted = json.dumps(name, ensure_ascii=False)
    return (
        f"{what} from the project {quoted}, not from this chat. Use it to answer, "
        "but don't save it to user memory unless the user asks you to."
    )
