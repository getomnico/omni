-- When the user last made an authenticated request, by session or API key.
-- The web app writes it at most once every few minutes per user, so it is
-- approximate by that much.
ALTER TABLE users ADD COLUMN last_active_at TIMESTAMPTZ;

-- updated_at says when the user's profile last changed. Recording a login or
-- activity isn't a profile change, so it leaves updated_at alone.
DROP TRIGGER IF EXISTS update_users_updated_at ON users;
CREATE TRIGGER update_users_updated_at BEFORE UPDATE ON users
    FOR EACH ROW
    WHEN (NEW.last_active_at IS NOT DISTINCT FROM OLD.last_active_at
          AND NEW.last_login_at IS NOT DISTINCT FROM OLD.last_login_at)
    EXECUTE FUNCTION update_updated_at_column();
