-- Every source now has one "Allow write tools" setting, stored as
-- config.read_only = false. A source without the key has write tools off.
-- Fold the older per-connector flags into it so explicit choices carry over.

-- Snowflake allowed writes only with write_tools_enabled = true and
-- read_only = false.
UPDATE sources
SET config = (config - 'write_tools_enabled') || jsonb_build_object(
        'read_only',
        NOT (
            COALESCE((config ->> 'write_tools_enabled')::boolean, false)
            AND NOT COALESCE((config ->> 'read_only')::boolean, true)
        )
    )
WHERE source_type = 'snowflake';

-- Remote MCP servers stored write_tools_enabled when an admin chose.
UPDATE sources
SET config = (config - 'write_tools_enabled') || jsonb_build_object(
        'read_only',
        NOT (config ->> 'write_tools_enabled')::boolean
    )
WHERE integration_type = 'remote_mcp'
  AND config ? 'write_tools_enabled';
