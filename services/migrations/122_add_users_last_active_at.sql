-- When the user last made an authenticated request, by session or API key.
-- The web app writes it at most once every few minutes per user, so it is
-- approximate by that much.
ALTER TABLE users ADD COLUMN last_active_at TIMESTAMPTZ;
