-- Deleting a chat, project or user runs one query per foreign key that points at
-- it, and each of these would otherwise scan the whole table. users.id and
-- projects.id are CHAR while these columns are VARCHAR, so Postgres compares them
-- as bpchar and can only use an index on that cast.
CREATE INDEX idx_memories_user_fk ON memories ((user_id::bpchar));
CREATE INDEX idx_memories_project_fk ON memories ((project_id::bpchar)) WHERE project_id IS NOT NULL;
CREATE INDEX idx_memories_created_by_fk ON memories ((created_by::bpchar)) WHERE created_by IS NOT NULL;
CREATE INDEX idx_memories_updated_by_fk ON memories ((updated_by::bpchar)) WHERE updated_by IS NOT NULL;
CREATE INDEX idx_memories_source_chat ON memories (source_chat_id) WHERE source_chat_id IS NOT NULL;
CREATE INDEX idx_memory_revisions_written_by_fk
    ON memory_revisions ((written_by::bpchar)) WHERE written_by IS NOT NULL;
CREATE INDEX idx_memory_revisions_source_chat
    ON memory_revisions (source_chat_id) WHERE source_chat_id IS NOT NULL;

-- Rebuilt with expires_at and updated_at. Search filters on the first and breaks
-- ties on the second, and with either of them missing ParadeDB reads every
-- matching row from the table instead of only the top results.
DROP INDEX memories_search_idx;

CREATE INDEX memories_search_idx ON memories
USING bm25 (
    id,
    (subject::pdb.icu('ascii_folding=true')),
    (subject::pdb.icu('alias=subject_en', 'stemmer=english', 'ascii_folding=true')),
    (content::pdb.icu('ascii_folding=true')),
    (content::pdb.icu('alias=content_en', 'stemmer=english', 'ascii_folding=true')),
    (user_id::pdb.literal),
    (scope::pdb.literal),
    (project_id::pdb.literal),
    (kind::pdb.literal),
    expires_at,
    updated_at
)
WITH (key_field = 'id');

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
