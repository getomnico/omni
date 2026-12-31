"""WidgetToolHandler: render_widget shows UI inside the conversation.

A widget is either a spec of built-in elements, which the web app draws with
its own components, or a custom Svelte/HTML component from the sandbox
workspace, compiled and shown in a sandboxed frame.
"""

from __future__ import annotations

import json
import logging

import httpx
from anthropic.types import ToolParam
from pydantic import ValidationError

from tools.registry import ToolContext, ToolResult
from tools.sandbox_handler import (
    component_path_error,
    parse_component_build_result,
    parse_file_stat,
)
from tools.widget_schema import RenderWidgetInput

logger = logging.getLogger(__name__)

RENDER_WIDGET_TOOL_NAME = "render_widget"
DEFAULT_COMPONENT_HEIGHT = 420

_ELEMENTS_DESCRIPTION = """Built-in elements, drawn top to bottom. Each is an object with a `type`:
- text: {markdown}. Short notes inside the widget.
- metrics: {items: [{label, value, delta?, sentiment?: positive|negative|neutral, caption?}]}. KPI cards; value and delta are display strings such as "5,715" or "+33%".
- chart: {kind: bar|line|area|pie, title?, x_key, series: [{key, label?}], data: [{<x_key>: label, <series key>: number}], stacked?, value_prefix?, value_suffix?}. Pie takes one series.
- table: {title?, columns: [{key, label, align?: left|right}], rows: [{<column key>: value}], page_size?}. Sortable; filterable when long.
- progress: {label, value, max? (default 100), caption?}.
- files: {items: [{title, url?, source?, subtitle?}]}. Cards for documents; use the document's URL from search results.
- buttons: {items: [{label, prompt}]}. Suggested follow-ups; clicking one sends its prompt as the user's next message.
- section: {title, open?, elements: [...]}. Expandable section holding text, metrics, chart, table, progress, files or buttons.
- form: {id, title?, description?, fields: [...], submit_label?}. Field types, each {id, label, description?, required?, ...}:
  text {placeholder?, default?, multiline?}; select / radio / segmented {options: [{value, label}], default?}; checkboxes {options, default?: [values]}; checkbox / switch {default?: bool}; slider {min, max, step?, default?, value_suffix?}; date {default?, min?, max?} as YYYY-MM-DD.
Ids are lowercase snake_case.

Layout:
- Keep labels short. Put the number in a metric's value and detail in a caption of a few words.
- Give a table only the columns that answer the question, ideally 6 or fewer, with the row's name first. Write codes from source systems as words ("Contract sent", not "contractsent").
- Group related checkbox options under one field and name the group in its label, instead of repeating it in every option. Split a very long checklist into stages and show the current one.
- Don't add numbering or symbols such as check marks to labels."""

RENDER_WIDGET_TOOL: ToolParam = {
    "name": RENDER_WIDGET_TOOL_NAME,
    "description": (
        "Show UI to the user inside the conversation: KPI cards, charts, tables, progress bars, "
        "file cards, suggested follow-up buttons, expandable sections and forms. Use it when a "
        "visual or an input control serves the user better than prose, for example numbers over "
        "time, comparisons, or a choice with several settings. Don't repeat a widget's content "
        "in your text. Pass `elements` for built-in elements (preferred: fast and themed). For "
        "something the built-in elements can't do, write a Svelte component (or a self-contained "
        "HTML file) in the scratch workspace and pass `component_path`; load the `components` "
        "skill first for the Svelte SDK.\n\n"
        "When a widget has a form, end your turn after it: the user's answers come back as their "
        "next message, inside a <widget_response> block."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "Optional short title, shown in the activity log.",
            },
            "elements": {
                "type": "array",
                "description": _ELEMENTS_DESCRIPTION,
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": [
                                "text",
                                "metrics",
                                "chart",
                                "table",
                                "progress",
                                "files",
                                "buttons",
                                "section",
                                "form",
                            ],
                        }
                    },
                    "required": ["type"],
                    # Some models send only the fields named here unless told otherwise.
                    "additionalProperties": True,
                },
            },
            "component_path": {
                "type": "string",
                "description": "Instead of elements: a .svelte file (compiled with Omni's component SDK) or a self-contained .html file in the scratch workspace.",
            },
            "height": {
                "type": "integer",
                "minimum": 160,
                "maximum": 800,
                "description": f"Frame height in pixels for a component_path widget (default {DEFAULT_COMPONENT_HEIGHT}).",
            },
        },
    },
}


def _error(text: str) -> ToolResult:
    return ToolResult(content=[{"type": "text", "text": text}], is_error=True)


def _format_validation_error(error: ValidationError) -> str:
    lines = []
    for issue in error.errors()[:12]:
        location = ".".join(str(part) for part in issue["loc"])
        lines.append(f"- {location or 'input'}: {issue['msg']}")
    return "Invalid widget:\n" + "\n".join(lines)


class WidgetToolHandler:
    """Validates render_widget calls; builds custom components in the sandbox."""

    def __init__(self, sandbox_url: str | None) -> None:
        self._sandbox_url = sandbox_url.rstrip("/") if sandbox_url else None

    def get_tools(self) -> list[ToolParam]:
        return [RENDER_WIDGET_TOOL]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == RENDER_WIDGET_TOOL_NAME

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        try:
            widget = RenderWidgetInput.model_validate(tool_input)
        except ValidationError as error:
            return _error(_format_validation_error(error))

        if widget.component_path is not None:
            return await self._render_component(widget, context)

        forms = widget.forms()
        if forms:
            names = ", ".join(form.id for form in forms)
            return ToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"Widget shown with form {names}. End your turn now; the user's "
                            "answers will arrive as their next message."
                        ),
                    }
                ]
            )
        return ToolResult(
            content=[{"type": "text", "text": "Widget shown to the user."}]
        )

    async def _render_component(
        self, widget: RenderWidgetInput, context: ToolContext
    ) -> ToolResult:
        if self._sandbox_url is None:
            return _error(
                "Custom components need the sandbox, which is not configured. Use elements instead."
            )
        path = widget.component_path
        assert path is not None
        is_svelte = path.endswith(".svelte")
        path_error = component_path_error(
            path, ".svelte" if is_svelte else ".html", "component_path"
        )
        if path_error:
            return _error(path_error)

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                html_path = path
                if is_svelte:
                    html_path = path.removesuffix(".svelte") + ".html"
                    resp = await client.post(
                        f"{self._sandbox_url}/components/build",
                        json={
                            "source_path": path,
                            "output_path": html_path,
                            "chat_id": context.chat_id,
                        },
                    )
                    if resp.status_code != 200:
                        return _error(_sandbox_error_text(resp))
                    built = parse_component_build_result(resp.json())
                    if built is None or built["path"] != html_path:
                        return _error(
                            "Sandbox returned invalid component build metadata."
                        )

                resp = await client.post(
                    f"{self._sandbox_url}/files/stat",
                    json={"path": html_path, "chat_id": context.chat_id},
                )
                if resp.status_code != 200:
                    return _error(_sandbox_error_text(resp))
                stat = parse_file_stat(resp.json())
        except httpx.TimeoutException:
            return _error("Building the component timed out.")
        except httpx.HTTPError as error:
            logger.error(f"render_widget sandbox request failed: {error}")
            return _error(f"Sandbox error: {error}")

        if stat is None or stat["path"] != html_path:
            return _error("Sandbox returned invalid file metadata.")
        if not stat["exists"]:
            return _error(f"File not found: {html_path}")
        if stat["content_type"] != "text/html":
            return _error("component_path must be a .svelte or .html file.")

        url = f"/api/chat/{context.chat_id}/artifacts/{html_path}"
        if stat["version"]:
            url = f"{url}?v={stat['version']}"
        result = {
            "kind": "component",
            "artifact": {
                "url": url,
                "title": widget.title or html_path.rsplit("/", 1)[-1],
                "content_type": "text/html",
                "size_bytes": stat["size_bytes"],
                "version": stat["version"],
                "display_mode": "inline",
                "inline_height": widget.height or DEFAULT_COMPONENT_HEIGHT,
            },
        }
        return ToolResult(content=[{"type": "text", "text": json.dumps(result)}])


def _sandbox_error_text(resp: httpx.Response) -> str:
    try:
        detail = resp.json().get("detail")
    except ValueError:
        detail = None
    return detail if isinstance(detail, str) else resp.text
