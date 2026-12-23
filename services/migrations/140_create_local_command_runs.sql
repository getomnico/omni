-- Commands the desktop app decided about. The app asks the user itself, so the workspace
-- can't approve a command; it records what the app reports.
CREATE TABLE local_command_runs (
    id CHAR(26) PRIMARY KEY,
    chat_id CHAR(26) NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    user_id CHAR(26) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id CHAR(26) REFERENCES devices(id) ON DELETE SET NULL,
    tool_call_id TEXT,
    root_label TEXT NOT NULL,
    command TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'declined', 'allowed_by_prefix')),
    -- The stored prefix that let the command run without asking.
    prefix TEXT,
    decided_at TIMESTAMPTZ NOT NULL,
    -- Null when the command didn't run, or was stopped or timed out.
    exit_code INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((decision = 'allowed_by_prefix') = (prefix IS NOT NULL))
);

CREATE INDEX idx_local_command_runs_chat_id ON local_command_runs(chat_id);
