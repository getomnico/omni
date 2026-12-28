-- As in 134, and a chat that leaves a project also drops its waiting memory review, or
-- what was written inside the project would be saved as if it had been written outside.
CREATE OR REPLACE FUNCTION update_chats_before_update()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        NEW.memory_snapshot = NULL;
        NEW.updated_at = NOW();
        IF OLD.project_id IS NOT NULL THEN
            DELETE FROM chat_memory_reviews WHERE chat_id = OLD.id;
        END IF;
    ELSIF NEW.memory_snapshot IS NOT DISTINCT FROM OLD.memory_snapshot THEN
        NEW.updated_at = NOW();
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
