-- Sub-agents now outlive the `delegate` call that started them. When the chat
-- run ends for a sub-agent's approval, this is the `wait_for_subagents` call
-- that ended it; resuming the chat runs that call again.
ALTER TABLE agent_runs ADD COLUMN waiting_tool_call_id TEXT;
