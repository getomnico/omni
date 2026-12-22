-- Memory is on by default. Migration 089 seeded it as off on every install, so
-- turn it on where nobody has changed that row since. 'chat' is one of the two
-- values that mean on, and the one the settings pages can show today.
UPDATE configuration
SET value = '{"value": "chat"}'
WHERE scope = 'global'
  AND key = 'memory_mode_default'
  AND value = '{"value": "off"}'
  AND updated_at = created_at;

-- Storing or clearing a chat's memory block is not activity in the chat. Clearing
-- touches every chat of a user, which would otherwise all move to the top of the
-- chat list. A chat that changes project must not keep a block that shows the old
-- project's memory.
CREATE FUNCTION update_chats_before_update()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        NEW.memory_snapshot = NULL;
        NEW.updated_at = NOW();
    ELSIF NEW.memory_snapshot IS NOT DISTINCT FROM OLD.memory_snapshot THEN
        NEW.updated_at = NOW();
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER update_chats_updated_at ON chats;

CREATE TRIGGER update_chats_updated_at
    BEFORE UPDATE ON chats
    FOR EACH ROW EXECUTE FUNCTION update_chats_before_update();
