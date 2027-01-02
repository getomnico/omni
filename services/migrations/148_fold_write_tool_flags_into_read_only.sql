-- Every source now has one "Allow write tools" setting, stored as
-- config.read_only = false. A source without the key has write tools off.
-- Existing sources keep whatever they allowed before this change.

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

-- Remote MCP servers ran write tools unless write_tools_enabled was false.
UPDATE sources
SET config = (config - 'write_tools_enabled') || jsonb_build_object(
        'read_only',
        COALESCE(config -> 'write_tools_enabled' = 'false'::jsonb, false)
    )
WHERE integration_type = 'remote_mcp';

-- Native connectors ran their own write actions unless read_only was true,
-- but ran MCP write tools only with read_only = false. These connectors
-- offer only MCP write tools, so an unset key already meant writes off.
UPDATE sources
SET config = config || '{"read_only": false}'::jsonb
WHERE integration_type = 'connector'
  AND source_type NOT IN ('snowflake', 'jira', 'confluence', 'github', 'clickup', 'windshift')
  AND jsonb_typeof(config -> 'read_only') IS DISTINCT FROM 'boolean';
