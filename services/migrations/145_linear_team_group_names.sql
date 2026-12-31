-- Linear team groups are now named linear-team:<source id>:<team key> instead of
-- linear-team:<team key>. The connector only fetches what changed since its last sync, so the
-- groups and documents that are already here get the new names now.
CREATE FUNCTION pg_temp.linear_team_groups(names jsonb, source_id text) RETURNS jsonb
LANGUAGE sql IMMUTABLE AS $$
    SELECT jsonb_agg(
        CASE WHEN name ~ '^linear-team:[^:]+$'
             THEN 'linear-team:' || source_id || ':' || substr(name, length('linear-team:') + 1)
             ELSE name END
        ORDER BY position)
    FROM jsonb_array_elements_text(names) WITH ORDINALITY AS listed (name, position)
$$;

UPDATE groups g
SET email = pg_temp.linear_team_groups(jsonb_build_array(g.email), g.source_id) ->> 0
FROM sources s
WHERE s.id = g.source_id AND s.source_type = 'linear' AND g.email ~ '^linear-team:[^:]+$';

UPDATE documents d
SET permissions = jsonb_set(
    d.permissions, '{groups}', pg_temp.linear_team_groups(d.permissions -> 'groups', d.source_id))
FROM sources s
WHERE s.id = d.source_id AND s.source_type = 'linear'
  AND d.permissions ->> 'groups' LIKE '%"linear-team:%';

-- Events that a sync queued just before the upgrade.
UPDATE connector_events_queue q
SET payload = CASE
    WHEN q.payload ? 'group_email' THEN jsonb_set(
        q.payload, '{group_email}',
        pg_temp.linear_team_groups(jsonb_build_array(q.payload -> 'group_email'), q.source_id) -> 0)
    ELSE jsonb_set(
        q.payload, '{permissions,groups}',
        pg_temp.linear_team_groups(q.payload #> '{permissions,groups}', q.source_id))
    END
FROM sources s
WHERE s.id = q.source_id AND s.source_type = 'linear'
  AND q.status IN ('pending', 'processing', 'failed')
  AND (q.payload ->> 'group_email' LIKE 'linear-team:%'
       OR q.payload #>> '{permissions,groups}' LIKE '%"linear-team:%');

DROP FUNCTION pg_temp.linear_team_groups(jsonb, text);
