-- Extension sources are owned by a web extension rather than a connector
-- container. The extension pushes person events into them through the
-- connector manager, which never schedules or runs a sync for them.
ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_integration_type_check;
ALTER TABLE sources ADD CONSTRAINT sources_integration_type_check
    CHECK (integration_type IN ('connector', 'remote_mcp', 'extension'));

ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_source_type_check;
ALTER TABLE sources ADD CONSTRAINT sources_source_type_check
CHECK (
  (integration_type = 'connector' AND source_type IN (
    'google_drive', 'gmail', 'google_chat', 'confluence', 'jira', 'slack',
    'notion', 'web', 'github', 'local_files', 'file_system', 'fireflies',
    'hubspot', 'one_drive', 'share_point', 'outlook', 'outlook_calendar',
    'imap', 'clickup', 'linear', 'ms_teams', 'paperless_ngx', 'nextcloud',
    'google_ads', 'darwinbox', 'windshift', 'salesforce', 'snowflake', 'zendesk'
  ))
  OR (integration_type = 'remote_mcp' AND source_type ~ '^[a-z][a-z0-9_-]{1,49}$')
  OR (integration_type = 'extension' AND source_type = 'extension')
);
