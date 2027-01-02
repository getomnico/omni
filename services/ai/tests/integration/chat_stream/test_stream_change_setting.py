"""A settings change asked for by a model always waits for the user."""

from __future__ import annotations

import json

import pytest

from db.tool_approvals import ToolApprovalStatus
from tests.integration.chat_stream.test_stream_auto_approve import (
    CheckingLLM,
    approvals,
    of_type,
    run,
    set_mode,
)

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("redis_keys")
@pytest.mark.parametrize("mode", ["ask", "auto"])
async def test_it_asks_in_every_mode_and_reports_what_was_saved(
    seeded_chat, redis_client, db_pool, mode
):
    chat_id, _user_id, model_id = seeded_chat
    await set_mode(db_pool, chat_id, mode)
    llm = CheckingLLM(
        [
            (
                "tool_call",
                {
                    "name": "load_tool_set",
                    "input": {"toolset": "settings"},
                    "id": "toolu_load",
                },
            ),
            (
                "tool_call",
                {
                    "name": "change_setting",
                    "input": {"setting": "time_zone", "value": "Europe/Berlin"},
                    "id": "toolu_change",
                },
            ),
            ("text", "Done."),
        ],
        model_id,
        [],
    )

    events = await run(llm, redis_client, model_id, chat_id)

    [event] = of_type(events, "approval_required")
    assert event["tool_name"] == "change_setting"
    assert llm.prompts == []
    [row] = await approvals(chat_id)
    assert row.status == ToolApprovalStatus.PENDING
    assert row.action_name is None

    # What omni-web does on Approve.
    await db_pool.execute(
        "UPDATE tool_approvals SET status = 'approved', answer = $2::jsonb WHERE id = $1",
        row.id,
        json.dumps({"status": "saved", "message": "Done: change your time zone."}),
    )
    await run(llm, redis_client, model_id, chat_id)

    [row] = await approvals(chat_id)
    assert row.status == ToolApprovalStatus.COMPLETED
    assert "Done: change your time zone." in json.dumps(llm.calls[-1]["messages"])
