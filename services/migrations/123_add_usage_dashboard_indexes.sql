-- The usage dashboard reads chat messages and sync runs by date range across all
-- chats and sources. Without these it scans both tables in full.

CREATE INDEX IF NOT EXISTS idx_chat_messages_created_at
    ON chat_messages (created_at);

CREATE INDEX IF NOT EXISTS idx_sync_runs_created_at
    ON sync_runs (created_at);
