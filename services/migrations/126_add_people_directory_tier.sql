-- How authoritative each source type is about the people it reports. Connectors
-- declare this when they register. Source types with no row rank as 'app'.
CREATE TABLE source_type_directory_tiers (
    source_type TEXT PRIMARY KEY,
    directory_tier TEXT NOT NULL
        CHECK (directory_tier IN ('identity_provider', 'hr', 'app'))
);

-- Seeded so existing people can be backfilled before connectors re-register.
-- Extension sources have no connector, so their row only comes from here.
INSERT INTO source_type_directory_tiers (source_type, directory_tier) VALUES
    ('google_drive', 'identity_provider'),
    ('gmail', 'identity_provider'),
    ('google_chat', 'identity_provider'),
    ('one_drive', 'identity_provider'),
    ('share_point', 'identity_provider'),
    ('outlook', 'identity_provider'),
    ('outlook_calendar', 'identity_provider'),
    ('ms_teams', 'identity_provider'),
    ('extension', 'identity_provider'),
    ('darwinbox', 'hr');

-- The best tier of source that reports a person. NULL when no source reports
-- them, e.g. someone only seen in document emails.
ALTER TABLE people
    ADD COLUMN directory_tier TEXT
    CONSTRAINT people_directory_tier_check
    CHECK (directory_tier IN ('identity_provider', 'hr', 'app'));

UPDATE people p
SET directory_tier = CASE (
    SELECT min(
        CASE t.directory_tier
            WHEN 'identity_provider' THEN 1
            WHEN 'hr' THEN 2
            ELSE 3
        END
    )
    FROM sources s
    LEFT JOIN source_type_directory_tiers t ON t.source_type = s.source_type
    WHERE p.source_data ? s.id::text
)
    WHEN 1 THEN 'identity_provider'
    WHEN 2 THEN 'hr'
    ELSE 'app'
END
WHERE p.source_data <> '{}'::jsonb;
