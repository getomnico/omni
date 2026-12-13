-- The user's answer to an `ask_user_question` call. The call waits as a
-- pending approval; answering it resolves the approval and stores the answer.
ALTER TABLE tool_approvals ADD COLUMN IF NOT EXISTS answer JSONB;
