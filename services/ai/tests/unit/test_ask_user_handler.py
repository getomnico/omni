import pytest

from db.tool_approvals import ToolApproval, ToolApprovalStatus, ToolApprovalType
from tools.ask_user_handler import TOOL_NAME, AskUserHandler, validate_question_input
from tools.registry import ToolContext

VALID_INPUT = {
    "question": "Which quarter?",
    "options": [{"label": "Q1"}, {"label": "Q2", "description": "Apr to Jun"}],
}


def _approval(answer: dict | None) -> ToolApproval:
    return ToolApproval(
        id="a1",
        chat_id="c1",
        user_id="u1",
        tool_name=TOOL_NAME,
        tool_input=VALID_INPUT,
        status=ToolApprovalStatus.APPROVED,
        created_at=None,
        resolved_at=None,
        resolved_by=None,
        approval_type=ToolApprovalType.APPROVAL,
        tool_call_id="t1",
        source_id=None,
        source_type=None,
        provider=None,
        oauth_start_url=None,
        answer=answer,
    )


def test_valid_input_passes():
    assert validate_question_input(VALID_INPUT) is None


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"question": "Q?", "options": [{"label": "only one"}]},
        {"question": "Q?", "options": [{"label": "a"}, {"label": "a"}]},
        {"question": "Q?", "options": [{"label": str(i)} for i in range(5)]},
    ],
)
def test_invalid_input_is_reported(bad: dict):
    assert validate_question_input(bad) is not None


async def test_execute_returns_the_users_answer():
    handler = AskUserHandler()
    context = ToolContext(
        chat_id="c1",
        user_id="u1",
        approval=_approval({"selected": ["Q2"], "text": "after the audit"}),
    )
    result = await handler.execute(TOOL_NAME, VALID_INPUT, context)
    assert not result.is_error
    assert result.content[0]["text"] == (
        '{"selected": ["Q2"], "text": "after the audit"}'
    )


async def test_execute_without_answer_is_an_error():
    handler = AskUserHandler()
    context = ToolContext(chat_id="c1", user_id="u1", approval=_approval(None))
    result = await handler.execute(TOOL_NAME, VALID_INPUT, context)
    assert result.is_error
