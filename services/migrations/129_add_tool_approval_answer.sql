-- tool_approvals is the pause/resume mechanism for any tool call that blocks on the user, not
-- only approvals: OAuth prompts (approval_type 'oauth') and questions from ask_user_question
-- (answer holds the user's reply). The name is historical; rename the table later.
ALTER TABLE tool_approvals ADD COLUMN IF NOT EXISTS answer JSONB;

COMMENT ON TABLE tool_approvals IS
    'Blocking user interrupts for tool calls: approvals, OAuth prompts and agent questions. Named for the original use; the approval flow is reused for the rest.';
COMMENT ON COLUMN tool_approvals.answer IS
    'The user''s reply to an ask_user_question call: {"selected": [labels], "text": optional free text}.';
