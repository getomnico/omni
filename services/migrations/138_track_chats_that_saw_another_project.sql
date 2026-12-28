-- Projects whose content a chat may hold: it read their chats or memory, or it was in
-- them before. Nothing Omni says in a chat that saw another project is saved to memory,
-- or that project's facts would leave the project.
ALTER TABLE chats ADD COLUMN seen_project_ids TEXT[] NOT NULL DEFAULT '{}';

-- The last message_seq_num when the chat last left a project. The memory review never
-- reads up to it, or what was written inside would be saved as if written outside.
ALTER TABLE chats ADD COLUMN left_project_seq INTEGER NOT NULL DEFAULT 0;

CREATE OR REPLACE FUNCTION update_chats_before_update()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        NEW.memory_snapshot = NULL;
        NEW.updated_at = NOW();
        IF OLD.project_id IS NOT NULL THEN
            NEW.seen_project_ids = ARRAY(
                SELECT DISTINCT unnest(NEW.seen_project_ids || OLD.project_id::text)
            );
            NEW.left_project_seq = COALESCE(
                (SELECT MAX(message_seq_num) FROM chat_messages WHERE chat_id = OLD.id), 0
            );
            -- The waiting review may name deleted entries of the project, and would also
            -- read a message queued inside it but stored after the move.
            DELETE FROM chat_memory_reviews WHERE chat_id = OLD.id;
        END IF;
    ELSIF NEW.memory_snapshot IS NOT DISTINCT FROM OLD.memory_snapshot
        AND NEW.seen_project_ids = OLD.seen_project_ids THEN
        NEW.updated_at = NOW();
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
