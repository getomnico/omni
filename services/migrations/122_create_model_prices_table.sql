-- Dollar prices per million tokens, used to put a cost on each usage ledger
-- row when it is written. omni-ai is the only writer: it syncs the built-in
-- prices from its price file at startup, and adds or removes admin overrides
-- through its API.
--
-- model_pattern is an exact model name, or a prefix ending in '*'.
CREATE TABLE model_prices (
    id                  CHAR(26) PRIMARY KEY,
    provider_type       TEXT NOT NULL,
    model_pattern       TEXT NOT NULL,
    input_per_mtok      NUMERIC(12,6) NOT NULL,
    output_per_mtok     NUMERIC(12,6) NOT NULL,
    cache_read_per_mtok NUMERIC(12,6),
    cache_write_per_mtok NUMERIC(12,6),
    per_request         NUMERIC(12,6),
    source              TEXT NOT NULL CHECK (source IN ('builtin', 'admin')),
    effective_from      TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE model_prices IS 'Model prices in US dollars per million tokens; a new row replaces the old price from its effective_from time';
COMMENT ON COLUMN model_prices.cache_read_per_mtok IS 'NULL means cache reads are charged at the input price';
COMMENT ON COLUMN model_prices.cache_write_per_mtok IS 'NULL means cache writes are charged at the input price';
COMMENT ON COLUMN model_prices.per_request IS 'US dollars charged per request, for calls priced per request';

CREATE INDEX idx_model_prices_lookup ON model_prices(provider_type, effective_from);
