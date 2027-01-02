"""Which scheduled task tools wait for the user."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from scheduled_tasks.service import ScheduledTaskService
from tools.registry import ToolContext
from tools.scheduled_task_handler import LIST_TASKS, ScheduledTaskToolHandler


@pytest.mark.asyncio
async def test_everything_but_listing_waits_for_the_user():
    service = AsyncMock(spec=ScheduledTaskService)
    handler = ScheduledTaskToolHandler(service, can_email=False)
    context = ToolContext(chat_id="c", user_id="u")
    for tool in (definition["name"] for definition in handler.get_tools()):
        assert handler.requires_approval(tool) is (tool != LIST_TASKS)
        if tool != LIST_TASKS:
            refused = await handler.execute(tool, {"id": "t"}, context)
            assert refused.is_error
    assert service.mock_calls == []
