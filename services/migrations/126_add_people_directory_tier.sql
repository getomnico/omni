-- The best tier of source that reports a person. NULL when no source reports
-- them, e.g. someone only seen in document emails.
ALTER TABLE people
    ADD COLUMN directory_tier TEXT
    CONSTRAINT people_directory_tier_check
    CHECK (directory_tier IN ('identity_provider', 'hr', 'app'));

UPDATE people p
SET directory_tier = CASE
    WHEN EXISTS (
        SELECT 1 FROM sources s
        WHERE p.source_data ? s.id::text
          AND s.source_type IN (
              'google_drive', 'gmail', 'google_chat', 'one_drive',
              'share_point', 'outlook', 'outlook_calendar', 'ms_teams'
          )
    ) THEN 'identity_provider'
    WHEN EXISTS (
        SELECT 1 FROM sources s
        WHERE p.source_data ? s.id::text AND s.source_type = 'darwinbox'
    ) THEN 'hr'
    ELSE 'app'
END
WHERE p.source_data <> '{}'::jsonb;
