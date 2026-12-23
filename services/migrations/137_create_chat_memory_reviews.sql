-- Chats with messages that the background memory review hasn't read yet. A row
-- exists only while a review is waiting or running, so the table stays small.
CREATE TABLE chat_memory_reviews (
    chat_id CHAR(26) PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
    user_id CHAR(26) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- Messages up to this message_seq_num are never read.
    reviewed_seq INTEGER NOT NULL,
    due_at TIMESTAMPTZ NOT NULL,
    -- Entries deleted while the review waits, so that it doesn't save them again.
    forgotten TEXT[] NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0,
    claim_token CHAR(26),
    lease_expires_at TIMESTAMPTZ,
    CHECK ((claim_token IS NULL) = (lease_expires_at IS NULL))
);

CREATE INDEX idx_chat_memory_reviews_due_at ON chat_memory_reviews(due_at);
CREATE INDEX idx_chat_memory_reviews_user_id ON chat_memory_reviews(user_id);
