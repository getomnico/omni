"""Unit tests for lazy connector tool loading state.

These cover conversation-history reconstruction. Real searcher/Postgres coverage
for capability search lives in services/searcher/tests/integration_tests.rs.
"""

from __future__ import annotations

from typing import cast

import pytest
from anthropic.types import MessageParam, ToolResultBlockParam, ToolUseBlockParam

from tools.meta_handler import loaded_tools_from_history
from tools.connector_handler import ConnectorAction, ConnectorToolHandler


def _action(source_id: str, source_type: str, action_name: str) -> ConnectorAction:
    return ConnectorAction(
        source_id=source_id,
        source_type=source_type,
        source_name=source_type,
        action_name=action_name,
        description=f"{action_name} on {source_type}",
        input_schema={"type": "object", "properties": {}},
        mode="write",
    )


def _connector_with(actions: list[ConnectorAction]) -> ConnectorToolHandler:
    handler = ConnectorToolHandler(
        connector_manager_url="http://unused", user_id="u1", is_admin=True
    )
    handler._build_tools(actions)
    handler._initialized = True
    return handler


@pytest.mark.asyncio
async def test_chat_resume_restores_loaded_tool_from_successful_tool_call():
    connector_handler = _connector_with(
        [
            _action("src-gmail-1", "gmail", "send_email"),
            _action("src-slack-1", "slack", "post_message"),
        ]
    )

    messages = [
        cast(
            MessageParam,
            {
                "role": "assistant",
                "content": [
                    ToolUseBlockParam(
                        type="tool_use",
                        id="toolu_1",
                        name="load_tool",
                        input={"tool_name": "gmail__send_email"},
                    )
                ],
            },
        ),
        cast(
            MessageParam,
            {
                "role": "user",
                "content": [
                    ToolResultBlockParam(
                        type="tool_result",
                        tool_use_id="toolu_1",
                        content=[
                            {
                                "type": "text",
                                "text": "Loaded tool: gmail__send_email",
                            }
                        ],
                        is_error=False,
                    )
                ],
            },
        ),
    ]

    loaded = loaded_tools_from_history(messages, connector_handler)
    names = {t["name"] for t in connector_handler.filtered_tools(loaded)}
    assert names == {"gmail__send_email"}


@pytest.mark.asyncio
async def test_chat_resume_restores_unique_exact_tool_search_match():
    connector_handler = _connector_with(
        [
            _action("src-windshift-1", "windshift", "add_comment"),
            _action("src-windshift-1", "windshift", "delete_comment"),
        ]
    )

    messages = [
        cast(
            MessageParam,
            {
                "role": "assistant",
                "content": [
                    ToolUseBlockParam(
                        type="tool_use",
                        id="toolu_1",
                        name="tool_search",
                        input={"query": "add_comment"},
                    )
                ],
            },
        ),
        cast(
            MessageParam,
            {
                "role": "user",
                "content": [
                    ToolResultBlockParam(
                        type="tool_result",
                        tool_use_id="toolu_1",
                        content=[
                            {
                                "type": "text",
                                "text": (
                                    "Exact match loaded and now callable: "
                                    "windshift__add_comment"
                                ),
                            }
                        ],
                        is_error=False,
                    )
                ],
            },
        ),
    ]

    loaded = loaded_tools_from_history(messages, connector_handler)

    assert loaded == {"windshift__add_comment"}


@pytest.mark.asyncio
async def test_chat_resume_restores_tools_from_exact_source_search():
    connector_handler = _connector_with(
        [
            _action("src-windshift-1", "windshift", "add_comment"),
            _action("src-windshift-1", "windshift", "delete_comment"),
        ]
    )
    messages = [
        cast(
            MessageParam,
            {
                "role": "assistant",
                "content": [
                    ToolUseBlockParam(
                        type="tool_use",
                        id="toolu_1",
                        name="tool_search",
                        input={"query": "windshift"},
                    )
                ],
            },
        ),
        cast(
            MessageParam,
            {
                "role": "user",
                "content": [
                    ToolResultBlockParam(
                        type="tool_result",
                        tool_use_id="toolu_1",
                        content=[
                            {"type": "text", "text": "Exact source match loaded."}
                        ],
                        is_error=False,
                    )
                ],
            },
        ),
    ]

    loaded = loaded_tools_from_history(messages, connector_handler)

    assert loaded == {"windshift__add_comment", "windshift__delete_comment"}


@pytest.mark.asyncio
async def test_chat_resume_restores_loaded_tool_set_from_tool_call():
    connector_handler = _connector_with(
        [
            _action("src-gmail-1", "gmail", "send_email"),
            _action("src-gmail-1", "gmail", "list_threads"),
            _action("src-slack-1", "slack", "post_message"),
        ]
    )

    messages = [
        cast(
            MessageParam,
            {
                "role": "assistant",
                "content": [
                    ToolUseBlockParam(
                        type="tool_use",
                        id="toolu_1",
                        name="load_tool_set",
                        input={"source_type": "gmail"},
                    )
                ],
            },
        ),
        cast(
            MessageParam,
            {
                "role": "user",
                "content": [
                    ToolResultBlockParam(
                        type="tool_result",
                        tool_use_id="toolu_1",
                        content=[{"type": "text", "text": "Loaded tool set."}],
                        is_error=False,
                    )
                ],
            },
        ),
    ]

    loaded = loaded_tools_from_history(messages, connector_handler)
    names = {t["name"] for t in connector_handler.filtered_tools(loaded)}
    assert names == {"gmail__send_email", "gmail__list_threads"}
