-- Provider types for web search, web fetch and embeddings now come from the
-- provider registry in omni-ai, which validates them before the web app saves
-- a row. Dropping the CHECK constraints means a new provider no longer needs a
-- migration.
ALTER TABLE web_search_providers DROP CONSTRAINT IF EXISTS web_search_providers_provider_type_check;
ALTER TABLE web_fetch_providers DROP CONSTRAINT IF EXISTS web_fetch_providers_provider_type_check;
ALTER TABLE embedding_providers DROP CONSTRAINT IF EXISTS embedding_providers_provider_type_check;
