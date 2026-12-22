-- Built-in memory: short, titled notes the chat model keeps per user and per
-- project. Written only by omni-ai.

CREATE TABLE memories (
    -- Ids are VARCHAR, not CHAR like users.id: ParadeDB cannot index CHAR(n)
    -- columns, and user_id and project_id are indexed so that the owner filter
    -- runs inside the BM25 index.
    id VARCHAR(26) PRIMARY KEY,
    user_id VARCHAR(26) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- TEXT with a check rather than an enum so that wider scopes can be added
    -- later without a type migration.
    scope TEXT NOT NULL CHECK (scope IN ('user', 'project')),
    project_id VARCHAR(26) REFERENCES projects(id) ON DELETE CASCADE,
    created_by VARCHAR(26) REFERENCES users(id) ON DELETE SET NULL,
    updated_by VARCHAR(26) REFERENCES users(id) ON DELETE SET NULL,
    kind TEXT NOT NULL CHECK (kind IN ('core', 'note')),
    subject TEXT NOT NULL CHECK (char_length(subject) BETWEEN 1 AND 120),
    content TEXT NOT NULL CHECK (char_length(content) BETWEEN 1 AND 2000),
    -- Stays 'user' once the user has written the entry, which protects it from eviction.
    source TEXT NOT NULL CHECK (source IN ('assistant', 'user', 'import')),
    source_chat_id VARCHAR(26) REFERENCES chats(id) ON DELETE SET NULL,
    expires_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- No update trigger: marking an entry as used must not change updated_at.
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((scope = 'project') = (project_id IS NOT NULL))
);

CREATE UNIQUE INDEX idx_memories_subject
    ON memories (user_id, scope, project_id, kind, lower(subject)) NULLS NOT DISTINCT;

CREATE INDEX idx_memories_user_kind ON memories (user_id, kind, scope, project_id);

CREATE INDEX idx_memories_expires_at ON memories (expires_at) WHERE expires_at IS NOT NULL;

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
    (kind::pdb.literal)
)
WITH (key_field = 'id');

CREATE TABLE memory_revisions (
    id VARCHAR(26) PRIMARY KEY,
    memory_id VARCHAR(26) NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    -- The replaced version, and who wrote it, where and when.
    subject TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('assistant', 'user', 'import')),
    written_by VARCHAR(26) REFERENCES users(id) ON DELETE SET NULL,
    source_chat_id VARCHAR(26) REFERENCES chats(id) ON DELETE SET NULL,
    written_at TIMESTAMPTZ NOT NULL,
    replaced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_memory_revisions_memory ON memory_revisions (memory_id, replaced_at DESC);

-- The always-loaded memory block rendered on a chat's first turn, so that
-- every later turn sends the same text.
ALTER TABLE chats ADD COLUMN memory_snapshot TEXT;
