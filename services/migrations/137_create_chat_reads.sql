-- How far each chat's owner has read it. Kept apart from chats so that reading a
-- chat does not bump chats.updated_at and reorder the chat list.
CREATE TABLE chat_reads (
    chat_id VARCHAR(26) PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
    last_read_seq INTEGER NOT NULL
);

-- Existing history counts as read, so an upgrade does not mark every chat as new.
INSERT INTO chat_reads (chat_id, last_read_seq)
SELECT chat_id, MAX(message_seq_num)
FROM chat_messages
GROUP BY chat_id;
