-- Migration 089 stored `off` for every install, so a new default in code never
-- applies. created_at = updated_at means no admin has saved the setting since.
UPDATE configuration
SET value = '{"value": "on"}'
WHERE scope = 'global'
  AND key = 'memory_mode_default'
  AND value = '{"value": "off"}'
  AND updated_at = created_at;
