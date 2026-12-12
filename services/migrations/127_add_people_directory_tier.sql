-- The best tier of source that reports a person. NULL when no source reports
-- them, e.g. someone only seen in document emails.
ALTER TABLE people
    ADD COLUMN IF NOT EXISTS directory_tier TEXT
    CONSTRAINT people_directory_tier_check
    CHECK (directory_tier IN ('identity_provider', 'hr', 'app'));

-- Connectors send each source's tier with the person. Tag the data already
-- stored so it ranks correctly before the next sync.
UPDATE people p
SET source_data = (
    SELECT jsonb_object_agg(
        entry.key,
        entry.value || CASE
            WHEN s.source_type IN (
                'google_drive', 'gmail', 'google_chat', 'one_drive',
                'share_point', 'outlook', 'outlook_calendar', 'ms_teams'
            ) THEN '{"directory_tier": "identity_provider"}'::jsonb
            WHEN s.source_type = 'darwinbox'
                THEN '{"directory_tier": "hr"}'::jsonb
            ELSE '{}'::jsonb
        END
    )
    FROM jsonb_each(p.source_data) entry
    LEFT JOIN sources s ON s.id = entry.key
)
WHERE p.source_data <> '{}'::jsonb;

UPDATE people
SET directory_tier = CASE
    WHEN jsonb_path_exists(
        source_data, '$.* ? (@.directory_tier == "identity_provider")'
    ) THEN 'identity_provider'
    WHEN jsonb_path_exists(source_data, '$.* ? (@.directory_tier == "hr")')
        THEN 'hr'
    ELSE 'app'
END
WHERE source_data <> '{}'::jsonb;
