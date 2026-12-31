-- A sub-agent's conversation gets a chat of its own, so that every conversation is in
-- chat_messages. The chat is only shown inside the one that started the sub-agent.
ALTER TABLE chats ADD COLUMN parent_chat_id CHAR(26) REFERENCES chats(id) ON DELETE CASCADE;
CREATE INDEX idx_chats_parent_chat_id ON chats(parent_chat_id) WHERE parent_chat_id IS NOT NULL;
COMMENT ON COLUMN chats.parent_chat_id IS
    'Set on the chat of a sub-agent: the chat that started it. Such a chat is never listed or opened by itself';

ALTER TABLE agent_runs ADD COLUMN transcript_chat_id CHAR(26) REFERENCES chats(id) ON DELETE SET NULL;
CREATE INDEX idx_agent_runs_transcript_chat_id ON agent_runs(transcript_chat_id)
    WHERE transcript_chat_id IS NOT NULL;
COMMENT ON COLUMN agent_runs.chat_id IS 'Sub-agents: the chat that started the run';
COMMENT ON COLUMN agent_runs.transcript_chat_id IS 'Sub-agents: the chat that holds the run''s own messages';

-- Ids are ULIDs, so the run's id is free to use for its chat, and the log's for its message.
INSERT INTO chats (id, user_id, parent_chat_id, created_at, updated_at)
SELECT r.id, parent.user_id, parent.id, r.created_at, COALESCE(r.completed_at, r.created_at)
FROM agent_runs r
JOIN chats parent ON parent.id = r.chat_id
WHERE r.trigger_type = 'subagent';

UPDATE agent_runs SET transcript_chat_id = id WHERE trigger_type = 'subagent';

-- content_text stays empty: it is what chat search and the memory review read.
INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, created_at)
SELECT l.id, l.run_id,
       LAG(l.id) OVER (PARTITION BY l.run_id ORDER BY l.message_seq_num),
       l.message_seq_num + 1, l.message, l.created_at
FROM agent_run_logs l
JOIN agent_runs r ON r.id = l.run_id
WHERE r.trigger_type = 'subagent';

-- Anything that lists, searches or counts chats reads this instead of chats. It runs with
-- the rights of whoever queries it, so it can't get around rules on the table itself.
-- A migration that adds a column to chats has to create the view again to show it here.
CREATE VIEW listed_chats WITH (security_invoker = true) AS
SELECT * FROM chats WHERE NOT is_deleted AND parent_chat_id IS NULL;
