-- AssetFeed embedding provider.
ALTER TABLE embedding_providers DROP CONSTRAINT IF EXISTS embedding_providers_provider_type_check;
ALTER TABLE embedding_providers ADD CONSTRAINT embedding_providers_provider_type_check
    CHECK (provider_type IN ('local', 'jina', 'openai', 'cohere', 'bedrock', 'assetfeed'));

-- The searcher filters by dimensions to hit a partial HNSW index; add one for the 256-dim output.
CREATE INDEX IF NOT EXISTS idx_embeddings_vector_256 ON embeddings
    USING hnsw ((embedding::vector(256)) vector_cosine_ops)
    WITH (m = 32, ef_construction = 200)
    WHERE dimensions = 256;
