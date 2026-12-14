-- Durable registry of connectors and the source types they own.
--
-- A connector is one row, whatever its origin. Each source type (the slug stored
-- in sources.source_type) belongs to exactly one connector, so ownership no
-- longer depends on a connector being online or on a Redis entry. Redis only
-- says which connectors are alive right now.
--
-- delivery_mode says how data arrives:
--   pull  - a connector container that the connector manager syncs on a schedule
--   push  - something outside Omni sends data in (e.g. SCIM); never scheduled
--   none  - actions only, no data sync (remote MCP servers)

CREATE TABLE connectors (
    id TEXT PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9_:-]{0,99}$'),
    display_name TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (origin IN ('built_in', 'external', 'enterprise', 'remote_mcp')),
    delivery_mode TEXT NOT NULL CHECK (delivery_mode IN ('pull', 'push', 'none')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Slugs are permanent: copies of a slug live in documents, search filters and
-- events, so renaming one is not supported. Use aliases for friendlier names.
CREATE TABLE source_types (
    slug TEXT PRIMARY KEY CHECK (slug ~ '^[a-z][a-z0-9_-]{1,49}$'),
    connector_id TEXT NOT NULL REFERENCES connectors(id),
    aliases TEXT[] NOT NULL DEFAULT '{}',
    default_sync_interval_seconds INTEGER CHECK (default_sync_interval_seconds > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_source_types_connector_id ON source_types(connector_id);

-- A slug can never equal another type's alias, and an alias can never equal any
-- slug. Several types may share an alias on purpose (`email` covers gmail,
-- outlook and imap).
CREATE FUNCTION check_source_type_names() RETURNS trigger AS $$
DECLARE
    alias TEXT;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('source_type_names'));

    FOREACH alias IN ARRAY NEW.aliases LOOP
        IF alias !~ '^[a-z][a-z0-9_-]{1,49}$' THEN
            RAISE EXCEPTION 'invalid alias % for source type %', alias, NEW.slug
                USING ERRCODE = 'check_violation';
        END IF;
        IF alias = NEW.slug THEN
            RAISE EXCEPTION 'alias % repeats its own source type', alias
                USING ERRCODE = 'check_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM source_types WHERE slug = alias) THEN
            RAISE EXCEPTION 'alias % is already a source type', alias
                USING ERRCODE = 'unique_violation';
        END IF;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM source_types
        WHERE slug <> NEW.slug AND NEW.slug = ANY(aliases)
    ) THEN
        RAISE EXCEPTION 'source type % is already an alias of another source type', NEW.slug
            USING ERRCODE = 'unique_violation';
    END IF;

    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER source_types_check_names
    BEFORE INSERT OR UPDATE ON source_types
    FOR EACH ROW EXECUTE FUNCTION check_source_type_names();

INSERT INTO connectors (id, display_name, origin, delivery_mode) VALUES
    ('google', 'Google Workspace', 'built_in', 'pull'),
    ('slack', 'Slack', 'built_in', 'pull'),
    ('atlassian', 'Atlassian', 'built_in', 'pull'),
    ('filesystem', 'Local Files', 'built_in', 'pull'),
    ('fireflies', 'Fireflies', 'built_in', 'pull'),
    ('web', 'Web', 'built_in', 'pull'),
    ('imap', 'IMAP', 'built_in', 'pull'),
    ('nextcloud', 'Nextcloud', 'built_in', 'pull'),
    ('darwinbox', 'Darwinbox', 'built_in', 'pull'),
    ('zendesk', 'Zendesk', 'built_in', 'pull'),
    ('microsoft', 'Microsoft 365', 'built_in', 'pull'),
    ('github', 'GitHub', 'built_in', 'pull'),
    ('notion', 'Notion', 'built_in', 'pull'),
    ('hubspot', 'HubSpot', 'built_in', 'pull'),
    ('clickup', 'ClickUp', 'built_in', 'pull'),
    ('linear', 'Linear', 'built_in', 'pull'),
    ('paperless_ngx', 'Paperless-ngx', 'built_in', 'pull'),
    ('google_ads', 'Google Ads', 'built_in', 'pull'),
    ('salesforce', 'Salesforce', 'built_in', 'pull'),
    ('snowflake', 'Snowflake', 'built_in', 'pull'),
    ('windshift', 'Windshift', 'built_in', 'pull');

INSERT INTO source_types (slug, connector_id, aliases, default_sync_interval_seconds) VALUES
    ('google_drive', 'google', '{drive,gdrive}', 1800),
    ('gmail', 'google', '{email,mail}', 1800),
    ('google_chat', 'google', '{gchat,chat}', 1800),
    ('slack', 'slack', '{}', 1800),
    ('confluence', 'atlassian', '{wiki}', 3600),
    ('jira', 'atlassian', '{}', 3600),
    ('local_files', 'filesystem', '{}', 86400),
    ('file_system', 'filesystem', '{}', 3600),
    ('fireflies', 'fireflies', '{}', 3600),
    ('web', 'web', '{website}', 86400),
    ('imap', 'imap', '{email,mail}', 3600),
    ('nextcloud', 'nextcloud', '{}', 3600),
    ('darwinbox', 'darwinbox', '{}', 3600),
    ('zendesk', 'zendesk', '{}', 1800),
    ('one_drive', 'microsoft', '{onedrive}', 1800),
    ('share_point', 'microsoft', '{sharepoint}', 3600),
    ('outlook', 'microsoft', '{email,mail}', 1800),
    ('outlook_calendar', 'microsoft', '{}', 3600),
    ('ms_teams', 'microsoft', '{msteams}', 1800),
    ('github', 'github', '{gh}', 3600),
    ('notion', 'notion', '{}', 3600),
    ('hubspot', 'hubspot', '{}', 3600),
    ('clickup', 'clickup', '{click_up}', 3600),
    ('linear', 'linear', '{}', 3600),
    ('paperless_ngx', 'paperless_ngx', '{paperless}', 3600),
    ('google_ads', 'google_ads', '{googleads,ads}', 3600),
    ('salesforce', 'salesforce', '{sf}', 3600),
    ('snowflake', 'snowflake', '{sfdata}', 21600),
    ('windshift', 'windshift', '{}', 1800);

-- Remote MCP servers already in use keep their slug.
INSERT INTO connectors (id, display_name, origin, delivery_mode)
SELECT DISTINCT 'remote_mcp:' || source_type, source_type, 'remote_mcp', 'none'
FROM sources
WHERE integration_type = 'remote_mcp'
  AND source_type NOT IN (SELECT slug FROM source_types);

INSERT INTO source_types (slug, connector_id)
SELECT DISTINCT source_type, 'remote_mcp:' || source_type
FROM sources
WHERE integration_type = 'remote_mcp'
  AND source_type NOT IN (SELECT slug FROM source_types);

ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_source_type_check;
ALTER TABLE sources
    ADD CONSTRAINT sources_source_type_fkey
    FOREIGN KEY (source_type) REFERENCES source_types(slug);

-- Providers are free text now: custom connectors store credentials under their
-- own provider name.
ALTER TABLE service_credentials DROP CONSTRAINT IF EXISTS service_credentials_provider_check;
