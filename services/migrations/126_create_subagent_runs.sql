-- One row per sub-agent started by a chat's `delegate` tool call. omni-ai is
-- the only writer. The main conversation only carries each sub-agent's short
-- report; the full transcript lives here so the chat can show its steps.
CREATE TABLE subagent_runs (
    id             CHAR(26) PRIMARY KEY,
    chat_id        CHAR(26) NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    message_id     CHAR(26) REFERENCES chat_messages(id) ON DELETE CASCADE,
    tool_call_id   TEXT NOT NULL,
    task_index     INTEGER NOT NULL,
    title          TEXT NOT NULL,
    instructions   TEXT NOT NULL,
    model_id       CHAR(26),
    model_name     TEXT,
    allowed_tools  TEXT[],
    status         TEXT NOT NULL DEFAULT 'running',
    transcript     JSONB NOT NULL DEFAULT '[]'::jsonb,
    report         TEXT,
    error          TEXT,
    input_tokens   BIGINT NOT NULL DEFAULT 0,
    output_tokens  BIGINT NOT NULL DEFAULT 0,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at    TIMESTAMPTZ,
    CONSTRAINT subagent_runs_status_check CHECK (
        status IN ('running', 'waiting_for_approval', 'done', 'partial', 'failed', 'stopped')
    ),
    UNIQUE (chat_id, tool_call_id, task_index)
);

COMMENT ON COLUMN subagent_runs.message_id IS 'Assistant message that holds the delegate tool call';
COMMENT ON COLUMN subagent_runs.model_id IS 'models.id the sub-agent ran on; no foreign key so runs survive model deletion';
COMMENT ON COLUMN subagent_runs.allowed_tools IS 'Tool names the sub-agent was limited to; NULL means every tool';
COMMENT ON COLUMN subagent_runs.transcript IS 'The sub-agent conversation as Anthropic-format messages';

CREATE INDEX idx_subagent_runs_chat_id ON subagent_runs(chat_id);

ALTER TABLE token_usage_events ADD COLUMN subagent_run_id CHAR(26);
COMMENT ON COLUMN token_usage_events.subagent_run_id IS 'Sub-agent run that made the call, for purpose subagent';

ALTER TABLE tool_approvals
    ADD COLUMN subagent_run_id CHAR(26) REFERENCES subagent_runs(id) ON DELETE CASCADE;
