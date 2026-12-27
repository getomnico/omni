-- True once a chat may hold something learned from a project it isn't in: it read
-- that project's chats or memory, or it was in the project before. Nothing Omni says
-- in such a chat is saved to memory, or one project's facts would leave the project.
ALTER TABLE chats ADD COLUMN saw_other_project BOOLEAN NOT NULL DEFAULT FALSE;

CREATE OR REPLACE FUNCTION update_chats_before_update()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        NEW.memory_snapshot = NULL;
        NEW.updated_at = NOW();
        IF OLD.project_id IS NOT NULL THEN
            NEW.saw_other_project = TRUE;
            -- What was written while the chat was in the project must not be reviewed
            -- as if it had been written outside.
            DELETE FROM chat_memory_reviews WHERE chat_id = OLD.id;
        END IF;
    ELSIF NEW.memory_snapshot IS NOT DISTINCT FROM OLD.memory_snapshot
        AND NEW.saw_other_project IS NOT DISTINCT FROM OLD.saw_other_project THEN
        NEW.updated_at = NOW();
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Chats that may have read a project before this was tracked.
UPDATE chats c SET saw_other_project = TRUE
WHERE EXISTS (SELECT 1 FROM projects p WHERE p.user_id = c.user_id)
  AND EXISTS (
      SELECT 1 FROM chat_messages m
      WHERE m.chat_id = c.id
        AND jsonb_path_exists(
            m.message,
            '$.content[*] ? (@.type == "tool_use" && (
                @.name == "search_chats" || @.name == "read_chat" || @.name == "delegate"
                || (@.name == "search_memory" && exists(@.input.project))
            ))'
        )
  );
