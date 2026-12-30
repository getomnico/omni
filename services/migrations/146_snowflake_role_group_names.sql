-- Snowflake role groups are now named snowflake:role:<source id>:<role> instead of
-- snowflake:role:<role>. The connector only fetches what changed since its last sync, so the
-- groups and documents that are already here get the new names now.
CREATE FUNCTION pg_temp.snowflake_role_groups(names jsonb, source_id text) RETURNS jsonb
LANGUAGE sql IMMUTABLE AS $$
    SELECT jsonb_agg(
        CASE WHEN starts_with(name, 'snowflake:role:')
                  AND NOT starts_with(name, 'snowflake:role:' || source_id || ':')
             THEN 'snowflake:role:' || source_id || ':' || substr(name, length('snowflake:role:') + 1)
             ELSE name END
        ORDER BY position)
    FROM jsonb_array_elements_text(names) WITH ORDINALITY AS listed (name, position)
$$;

UPDATE groups g
SET email = pg_temp.snowflake_role_groups(jsonb_build_array(g.email), g.source_id) ->> 0
FROM sources s
WHERE s.id = g.source_id AND s.source_type = 'snowflake' AND starts_with(g.email, 'snowflake:role:');

UPDATE documents d
SET permissions = jsonb_set(
    d.permissions, '{groups}', pg_temp.snowflake_role_groups(d.permissions -> 'groups', d.source_id))
FROM sources s
WHERE s.id = d.source_id AND s.source_type = 'snowflake'
  AND d.permissions ->> 'groups' LIKE '%"snowflake:role:%';

-- Events that a sync queued just before the upgrade.
UPDATE connector_events_queue q
SET payload = CASE
    WHEN q.payload ? 'group_email' THEN jsonb_set(
        q.payload, '{group_email}',
        pg_temp.snowflake_role_groups(jsonb_build_array(q.payload -> 'group_email'), q.source_id) -> 0)
    ELSE jsonb_set(
        q.payload, '{permissions,groups}',
        pg_temp.snowflake_role_groups(q.payload #> '{permissions,groups}', q.source_id))
    END
FROM sources s
WHERE s.id = q.source_id AND s.source_type = 'snowflake'
  AND q.status IN ('pending', 'processing', 'failed')
  AND (q.payload ->> 'group_email' LIKE 'snowflake:role:%'
       OR q.payload #>> '{permissions,groups}' LIKE '%"snowflake:role:%');

DROP FUNCTION pg_temp.snowflake_role_groups(jsonb, text);
