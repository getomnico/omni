import json

import httpx
import pytest
import respx

from tools.registry import ToolContext
from tools.widget_handler import WidgetToolHandler


@pytest.fixture
def context() -> ToolContext:
    return ToolContext(chat_id="chat-1", user_id="user-1")


DASHBOARD = {
    "title": "Support volume",
    "elements": [
        {"type": "text", "markdown": "Volume is **up**."},
        {
            "type": "metrics",
            "items": [
                {
                    "label": "Opened",
                    "value": "5,715",
                    "delta": "+33%",
                    "sentiment": "negative",
                }
            ],
        },
        {
            "type": "chart",
            "kind": "line",
            "x_key": "week",
            "series": [{"key": "opened", "label": "Opened"}, {"key": "resolved"}],
            "data": [
                {"week": "Sep 22", "opened": 410, "resolved": 400},
                {"week": "Sep 29", "opened": 432, "resolved": None},
            ],
        },
        {
            "type": "table",
            "columns": [
                {"key": "team", "label": "Team"},
                {"key": "open", "label": "Open", "align": "right"},
            ],
            "rows": [{"team": "Billing", "open": 142}],
        },
        {
            "type": "section",
            "title": "Details",
            "elements": [
                {"type": "progress", "label": "Rollout", "value": 3, "max": 5}
            ],
        },
        {
            "type": "files",
            "items": [
                {
                    "title": "Policy",
                    "url": "https://docs.example.com/p",
                    "source": "Google Drive",
                }
            ],
        },
        {
            "type": "buttons",
            "items": [{"label": "By channel", "prompt": "Break it down by channel"}],
        },
    ],
}


@pytest.mark.asyncio
async def test_display_widget_is_accepted(context: ToolContext):
    result = await WidgetToolHandler(None).execute("render_widget", DASHBOARD, context)

    assert result.is_error is False
    assert result.content[0]["text"] == "Widget shown to the user."


@pytest.mark.asyncio
async def test_form_widget_tells_the_model_to_wait(context: ToolContext):
    widget = {
        "elements": [
            {
                "type": "form",
                "id": "digest",
                "fields": [
                    {
                        "id": "team",
                        "label": "Team",
                        "type": "select",
                        "options": [{"value": "billing", "label": "Billing"}],
                        "default": "billing",
                    },
                    {
                        "id": "how_often",
                        "label": "How often",
                        "type": "segmented",
                        "options": [
                            {"value": "daily", "label": "Daily"},
                            {"value": "weekly", "label": "Weekly"},
                        ],
                    },
                    {
                        "id": "start",
                        "label": "Start on",
                        "type": "date",
                        "default": "2026-12-14",
                    },
                    {
                        "id": "age",
                        "label": "Older than",
                        "type": "slider",
                        "min": 1,
                        "max": 12,
                        "default": 4,
                        "value_suffix": "h",
                    },
                    {
                        "id": "channels",
                        "label": "Channels",
                        "type": "checkboxes",
                        "options": [{"value": "email", "label": "Email"}],
                        "default": ["email"],
                    },
                    {"id": "note", "label": "Intro", "type": "text", "multiline": True},
                ],
            }
        ]
    }

    result = await WidgetToolHandler(None).execute("render_widget", widget, context)

    assert result.is_error is False
    assert "digest" in result.content[0]["text"]
    assert "End your turn" in result.content[0]["text"]


@pytest.mark.parametrize(
    ("widget", "message"),
    [
        ({}, "exactly one of elements or component_path"),
        ({"elements": [{"type": "map"}]}, "elements.0"),
        (
            {
                "elements": [
                    {
                        "type": "chart",
                        "kind": "pie",
                        "x_key": "x",
                        "series": [{"key": "a"}, {"key": "b"}],
                        "data": [{"x": "1", "a": 1, "b": 2}],
                    }
                ]
            },
            "one series",
        ),
        (
            {
                "elements": [
                    {
                        "type": "chart",
                        "kind": "bar",
                        "x_key": "x",
                        "series": [{"key": "a"}],
                        "data": [{"x": "1", "a": "lots"}],
                    }
                ]
            },
            "must be a number",
        ),
        (
            {
                "elements": [
                    {
                        "type": "form",
                        "id": "f",
                        "fields": [
                            {
                                "id": "a",
                                "label": "A",
                                "type": "select",
                                "options": [{"value": "x", "label": "X"}],
                                "default": "y",
                            }
                        ],
                    }
                ]
            },
            "not one of the option values",
        ),
        (
            {
                "elements": [
                    {
                        "type": "files",
                        "items": [{"title": "Bad", "url": "javascript:alert(1)"}],
                    }
                ]
            },
            "http(s)",
        ),
        (
            {"elements": [{"type": "text", "markdown": "hi"}], "height": 300},
            "height applies only",
        ),
    ],
)
@pytest.mark.asyncio
async def test_invalid_widgets_explain_the_problem(
    context: ToolContext, widget: dict, message: str
):
    result = await WidgetToolHandler(None).execute("render_widget", widget, context)

    assert result.is_error is True
    assert message in result.content[0]["text"]


@pytest.mark.asyncio
async def test_component_needs_the_sandbox(context: ToolContext):
    result = await WidgetToolHandler(None).execute(
        "render_widget", {"component_path": "components/App.svelte"}, context
    )

    assert result.is_error is True
    assert "sandbox" in result.content[0]["text"]


@pytest.mark.asyncio
@respx.mock
async def test_svelte_component_is_built_and_shown_inline(context: ToolContext):
    build = respx.post("http://sandbox.test/components/build").mock(
        return_value=httpx.Response(
            200,
            json={
                "path": "components/App.html",
                "size_bytes": 8192,
                "content_type": "text/html",
                "version": "v1",
            },
        )
    )
    respx.post("http://sandbox.test/files/stat").mock(
        return_value=httpx.Response(
            200,
            json={
                "path": "components/App.html",
                "size_bytes": 8192,
                "content_type": "text/html",
                "exists": True,
                "version": "v1",
            },
        )
    )

    result = await WidgetToolHandler("http://sandbox.test").execute(
        "render_widget",
        {
            "component_path": "components/App.svelte",
            "title": "Calculator",
            "height": 500,
        },
        context,
    )

    assert result.is_error is False
    assert json.loads(build.calls.last.request.content) == {
        "source_path": "components/App.svelte",
        "output_path": "components/App.html",
        "chat_id": "chat-1",
    }
    payload = json.loads(result.content[0]["text"])
    assert payload == {
        "kind": "component",
        "artifact": {
            "url": "/api/chat/chat-1/artifacts/components/App.html?v=v1",
            "title": "Calculator",
            "content_type": "text/html",
            "size_bytes": 8192,
            "version": "v1",
            "display_mode": "inline",
            "inline_height": 500,
        },
    }


@pytest.mark.asyncio
@respx.mock
async def test_html_component_skips_the_build(context: ToolContext):
    respx.post("http://sandbox.test/files/stat").mock(
        return_value=httpx.Response(
            200,
            json={
                "path": "chart.html",
                "size_bytes": 100,
                "content_type": "text/html",
                "exists": True,
                "version": None,
            },
        )
    )

    result = await WidgetToolHandler("http://sandbox.test").execute(
        "render_widget", {"component_path": "chart.html"}, context
    )

    assert result.is_error is False
    artifact = json.loads(result.content[0]["text"])["artifact"]
    assert artifact["url"] == "/api/chat/chat-1/artifacts/chart.html"
    assert artifact["inline_height"] == 420
    assert len(respx.calls) == 1


@pytest.mark.asyncio
@respx.mock
async def test_component_path_traversal_is_rejected(context: ToolContext):
    result = await WidgetToolHandler("http://sandbox.test").execute(
        "render_widget", {"component_path": "../App.svelte"}, context
    )

    assert result.is_error is True
    assert not respx.calls
