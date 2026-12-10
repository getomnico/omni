-- One row per paid model call. omni-ai is the only writer. A row is inserted,
-- marked once when the rollup job adds it into the usage totals, and deleted
-- after the raw retention window. No other updates.
--
-- No foreign keys, so usage history survives when the chat, user, agent or
-- model it points to is deleted.
CREATE TABLE token_usage_events (
    id                    CHAR(26) PRIMARY KEY,
    occurred_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    kind                  TEXT NOT NULL,
    purpose               TEXT NOT NULL,
    user_id               CHAR(26),
    chat_id               CHAR(26),
    agent_id              CHAR(26),
    agent_run_id          CHAR(26),
    team_id               TEXT,
    model_id              CHAR(26),
    model_name            TEXT,
    provider_type         TEXT NOT NULL,
    input_tokens          BIGINT NOT NULL DEFAULT 0,
    output_tokens         BIGINT NOT NULL DEFAULT 0,
    cache_read_tokens     BIGINT NOT NULL DEFAULT 0,
    cache_creation_tokens BIGINT NOT NULL DEFAULT 0,
    request_count         INTEGER NOT NULL DEFAULT 1,
    latency_ms            INTEGER,
    cost_cents            NUMERIC(20,6),
    price_id              CHAR(26),
    rolled_up_at          TIMESTAMPTZ
);

COMMENT ON TABLE token_usage_events IS 'Raw paid model calls, one row per call; kept for a short window after rollup';
COMMENT ON COLUMN token_usage_events.kind IS 'One of: llm, embedding';
COMMENT ON COLUMN token_usage_events.team_id IS 'Set by an extension; always NULL in core';
COMMENT ON COLUMN token_usage_events.cost_cents IS 'Cost in US cents, with fractions; NULL when the price is unknown';
COMMENT ON COLUMN token_usage_events.latency_ms IS 'Time from request start to the end of the stream';
COMMENT ON COLUMN token_usage_events.rolled_up_at IS 'When the row was added into the usage totals; NULL until then';

CREATE INDEX idx_token_usage_events_occurred_at ON token_usage_events(occurred_at);
CREATE INDEX idx_token_usage_events_user_occurred_at ON token_usage_events(user_id, occurred_at);
CREATE INDEX idx_token_usage_events_chat_id ON token_usage_events(chat_id);
CREATE INDEX idx_token_usage_events_unrolled ON token_usage_events(id) WHERE rolled_up_at IS NULL;

-- Rows are deleted continuously as they age out, so vacuum this table often
-- enough that the space is reused instead of growing.
ALTER TABLE token_usage_events SET (
    autovacuum_vacuum_scale_factor = 0.02,
    autovacuum_vacuum_insert_scale_factor = 0.02
);

-- Carry over history from model_usage, which this migration drops. Each
-- model_usage row is a running total, so it becomes one ledger row dated when
-- that total started. The rows are left unrolled, so the rollup job adds them
-- into the totals and then ages them out like any other raw row.
-- agent_id comes from the run; it stays NULL when the run no longer exists.
INSERT INTO token_usage_events (
    id, occurred_at, kind, purpose,
    user_id, chat_id, agent_id, agent_run_id,
    model_id, model_name, provider_type,
    input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
    request_count
)
SELECT
    u.id, u.created_at, 'llm', u.purpose,
    u.user_id, u.chat_id, r.agent_id, u.agent_run_id,
    u.model_id, u.model_name, u.provider_type,
    u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_creation_tokens,
    u.call_count
FROM model_usage u
LEFT JOIN agent_runs r ON r.id = u.agent_run_id;

-- Usage totals at three grains in one table. omni-ai's rollup job is the only
-- writer: it adds each raw row into its hour, day and month in the same
-- statement that marks the row rolled up, and deletes hour and day totals once
-- they pass their retention window. Month totals are kept.
--
-- bucket is when the hour, day or month starts. Hours are UTC hours. Days and
-- months follow omni-ai's USAGE_TIMEZONE setting.
--
-- cost_cents sums the rows that had a cost; unpriced_request_count counts the
-- requests that didn't, so a reader can tell a free call from an unknown price.
-- The fill factor leaves room for in-place updates as totals grow.
CREATE TABLE token_usage_rollups (
    grain                  TEXT NOT NULL CHECK (grain IN ('hour', 'day', 'month')),
    bucket                 TIMESTAMPTZ NOT NULL,
    kind                   TEXT NOT NULL,
    purpose                TEXT NOT NULL,
    user_id                CHAR(26),
    team_id                TEXT,
    agent_id               CHAR(26),
    model_id               CHAR(26),
    model_name             TEXT,
    provider_type          TEXT NOT NULL,
    input_tokens           BIGINT NOT NULL,
    output_tokens          BIGINT NOT NULL,
    cache_read_tokens      BIGINT NOT NULL,
    cache_creation_tokens  BIGINT NOT NULL,
    request_count          BIGINT NOT NULL,
    cost_cents             NUMERIC(20,6) NOT NULL,
    unpriced_request_count BIGINT NOT NULL
) WITH (fillfactor = 90);

COMMENT ON TABLE token_usage_rollups IS 'Usage totals by hour, day and month';
COMMENT ON COLUMN token_usage_rollups.bucket IS 'Start of the hour (UTC), or of the day or month in USAGE_TIMEZONE';

CREATE UNIQUE INDEX uq_token_usage_rollups ON token_usage_rollups (
    grain, bucket, kind, purpose, user_id, team_id, agent_id, model_id, model_name, provider_type
) NULLS NOT DISTINCT;
CREATE INDEX idx_token_usage_rollups_user ON token_usage_rollups(user_id, grain, bucket);

DROP TABLE model_usage;
