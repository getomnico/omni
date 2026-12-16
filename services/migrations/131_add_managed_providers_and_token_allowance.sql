-- Providers that the deployment defines in its environment, and a monthly
-- token allowance per model provider.
--
-- A managed provider is created and kept in step by the web service from its
-- MANAGED_* environment variables, and deleted when they are removed. Admins
-- can't edit or delete it, so its stored API key can't be sent to another URL.
-- There is at most one managed row per table, deleted or not.

ALTER TABLE model_providers
    ADD COLUMN managed BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN monthly_token_allowance BIGINT
        CHECK (monthly_token_allowance IS NULL OR monthly_token_allowance >= 0);

COMMENT ON COLUMN model_providers.managed IS
    'Defined by the deployment''s environment; admins can''t edit or delete it';
COMMENT ON COLUMN model_providers.monthly_token_allowance IS
    'Tokens the provider''s models may use each calendar month in USAGE_TIMEZONE; NULL means no limit';

CREATE UNIQUE INDEX idx_model_providers_single_managed
    ON model_providers ((TRUE)) WHERE managed;

ALTER TABLE embedding_providers
    ADD COLUMN managed BOOLEAN NOT NULL DEFAULT FALSE;

COMMENT ON COLUMN embedding_providers.managed IS
    'Defined by the deployment''s environment; admins can''t edit or delete it';

CREATE UNIQUE INDEX idx_embedding_providers_single_managed
    ON embedding_providers ((TRUE)) WHERE managed;
