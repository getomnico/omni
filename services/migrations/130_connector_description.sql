-- A connector's one-line description, so the integrations page can still
-- describe a connector whose container isn't running.
ALTER TABLE connectors ADD COLUMN IF NOT EXISTS description TEXT;
