-- Sub-agents started by a chat's `delegate` tool call are stored as agent runs
-- with trigger_type 'subagent'. They belong to a chat instead of an agent, and
-- their conversation goes to agent_run_logs. The main conversation only carries
-- each sub-agent's short report.
ALTER TABLE agent_runs
    ALTER COLUMN agent_id DROP NOT NULL,
    ADD COLUMN chat_id       CHAR(26) REFERENCES chats(id) ON DELETE CASCADE,
    ADD COLUMN message_id    CHAR(26) REFERENCES chat_messages(id) ON DELETE CASCADE,
    ADD COLUMN tool_call_id  TEXT,
    ADD COLUMN task_index    INTEGER,
    ADD COLUMN title         TEXT,
    ADD COLUMN instructions  TEXT,
    ADD COLUMN model_id      CHAR(26),
    ADD COLUMN model_name    TEXT,
    ADD COLUMN allowed_tools TEXT[],
    ADD COLUMN input_tokens  BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN output_tokens BIGINT NOT NULL DEFAULT 0;

ALTER TABLE agent_runs
    DROP CONSTRAINT agent_runs_status_check,
    DROP CONSTRAINT agent_runs_trigger_type_check,
    DROP CONSTRAINT agent_runs_running_lease_check;

ALTER TABLE agent_runs
    ADD CONSTRAINT agent_runs_status_check CHECK (
        status IN (
            'pending', 'running', 'waiting_for_approval',
            'completed', 'partial', 'failed', 'stopped'
        )
    ),
    ADD CONSTRAINT agent_runs_trigger_type_check
        CHECK (trigger_type IN ('manual', 'scheduled', 'subagent')),
    -- Sub-agents run inside the chat request, not through the background queue,
    -- so they hold no lease.
    ADD CONSTRAINT agent_runs_running_lease_check CHECK (
        status <> 'running'
        OR trigger_type = 'subagent'
        OR (claim_token IS NOT NULL AND lease_expires_at IS NOT NULL AND heartbeat_at IS NOT NULL)
    ),
    ADD CONSTRAINT agent_runs_owner_check CHECK (
        CASE
            WHEN trigger_type = 'subagent' THEN
                agent_id IS NULL
                AND chat_id IS NOT NULL
                AND tool_call_id IS NOT NULL
                AND task_index IS NOT NULL
                AND title IS NOT NULL
                AND instructions IS NOT NULL
            ELSE agent_id IS NOT NULL AND chat_id IS NULL
        END
    ),
    ADD CONSTRAINT agent_runs_subagent_task_unique UNIQUE (chat_id, tool_call_id, task_index);

COMMENT ON COLUMN agent_runs.message_id IS 'Sub-agents: assistant message that holds the delegate tool call';
COMMENT ON COLUMN agent_runs.model_id IS 'Sub-agents: models.id the run used; no foreign key so runs survive model deletion';
COMMENT ON COLUMN agent_runs.allowed_tools IS 'Sub-agents: tool names the run was limited to; NULL means every tool';

CREATE INDEX idx_agent_runs_chat_id ON agent_runs(chat_id) WHERE chat_id IS NOT NULL;

ALTER TABLE tool_approvals
    ADD COLUMN agent_run_id CHAR(26) REFERENCES agent_runs(id) ON DELETE CASCADE;
