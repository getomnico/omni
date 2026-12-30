-- Agents that people defined themselves become scheduled tasks of the same id. A task has
-- its owner's access and asks before it changes anything, so allowed_sources and
-- allowed_actions have no counterpart. The old tables stay for one more release.
WITH schedules AS (
    SELECT a.*,
           regexp_split_to_array(btrim(a.schedule_value), '\s+') AS fields,
           CASE WHEN a.schedule_type = 'interval' AND a.schedule_value ~ '^\d{1,9}$'
                THEN a.schedule_value::int / 3600.0 END AS hours
    FROM agents a
    WHERE NOT a.is_deleted
),
crons AS (
    SELECT s.*,
           CASE
               -- A task runs once an hour at most.
               WHEN hours <= 1 THEN '0 * * * *'
               WHEN hours <= 12 THEN
                   '0 */' || (SELECT min(step) FROM unnest(ARRAY[2, 3, 4, 6, 8, 12]) step WHERE step >= hours)
                   || ' * * *'
               WHEN hours < 48 THEN '0 9 * * *'
               WHEN hours < 168 THEN '0 9 */' || floor(hours / 24)::int || ' * *'
               WHEN hours IS NOT NULL THEN '0 9 * * 1'
               WHEN schedule_type = 'cron' AND cardinality(fields) = 5 THEN
                   array_to_string(
                       (CASE WHEN fields[1] ~ '^[0-5]?\d$' THEN fields[1] ELSE '0' END) || fields[2:5],
                       ' '
                   )
           END AS cron
    FROM schedules s
),
moved AS (
    SELECT c.*,
           -- An organization agent could read more than the admin who made it, so that
           -- person decides whether the task should run. An agent without a recent run
           -- was on, but on a server where agents were turned off.
           c.is_enabled AND c.agent_type = 'user' AND c.cron IS NOT NULL
               AND (
                   c.created_at > NOW() - INTERVAL '35 days'
                   OR EXISTS (
                       SELECT 1 FROM agent_runs r
                       WHERE r.agent_id = c.id AND r.created_at > NOW() - INTERVAL '35 days'
                   )
               ) AS stays_on
    FROM crons c
)
INSERT INTO scheduled_tasks (
    id, user_id, name, instructions, cron, timezone, model_id, status, created_at
)
SELECT m.id, m.user_id, m.name, m.instructions, COALESCE(m.cron, '0 9 * * *'), 'UTC', m.model_id,
       -- 20 is the most active tasks a person can have.
       CASE WHEN m.stays_on
                 AND row_number() OVER (PARTITION BY m.user_id, m.stays_on ORDER BY m.created_at DESC)
                     + (SELECT count(*) FROM scheduled_tasks t
                        WHERE t.user_id = m.user_id AND t.status = 'active' AND NOT t.is_deleted) <= 20
            THEN 'active' ELSE 'paused' END,
       m.created_at
FROM moved m;

COMMENT ON COLUMN scheduled_tasks.next_run_at IS
    'NULL once a task that runs once has had its turn, and until omni-ai has worked it out for a task that a migration added';

-- Nothing runs these any more.
UPDATE agent_runs
SET status = 'failed', completed_at = NOW(), error_message = 'Agents were replaced by scheduled tasks.'
WHERE agent_id IS NOT NULL AND status IN ('pending', 'running');
