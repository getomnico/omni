ALTER TABLE chats ADD COLUMN approval_mode TEXT NOT NULL DEFAULT 'ask'
    CHECK (approval_mode IN ('ask', 'auto'));

COMMENT ON COLUMN chats.approval_mode IS
    'ask: Omni asks before every change. auto: a model check lets small changes the user asked for go ahead';

-- The view keeps the columns chats had when it was created, so it needs the new one added.
CREATE OR REPLACE VIEW listed_chats WITH (security_invoker = true) AS
SELECT * FROM chats WHERE NOT is_deleted AND parent_chat_id IS NULL;

ALTER TABLE tool_approvals
    ADD COLUMN action_name TEXT,
    ADD COLUMN approval_source TEXT
        CHECK (approval_source IN ('person', 'model_check', 'always_allowed')),
    ADD COLUMN review_reason TEXT;

COMMENT ON COLUMN tool_approvals.action_name IS
    'The action of source_id this call runs. NULL when only a person may approve the call';
COMMENT ON COLUMN tool_approvals.approval_source IS
    'Who approved the call. NULL while it is pending, when it was denied, and for calls approved before this column existed';
COMMENT ON COLUMN tool_approvals.review_reason IS
    'Why the call went ahead without asking, or why the user was asked';
