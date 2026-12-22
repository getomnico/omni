-- Deleting a chat or a project follows these foreign keys into the memory
-- tables. Without an index each delete reads every user's entries.
CREATE INDEX idx_memories_source_chat ON memories (source_chat_id)
    WHERE source_chat_id IS NOT NULL;

CREATE INDEX idx_memory_revisions_source_chat ON memory_revisions (source_chat_id)
    WHERE source_chat_id IS NOT NULL;

CREATE INDEX idx_memories_project ON memories (project_id)
    WHERE project_id IS NOT NULL;
