-- The Linear connector now works out who can open each project and document from the teams and
-- people it belongs to, and no longer marks any as public. What was public until now is hidden, and
-- without a checkpoint the next sync fetches everything again and sets the right access.
UPDATE documents d
SET permissions = jsonb_set(d.permissions, '{public}', 'false')
FROM sources s
WHERE s.id = d.source_id AND s.source_type = 'linear' AND d.permissions -> 'public' = 'true';

-- Events that a sync queued just before the upgrade.
UPDATE connector_events_queue q
SET payload = jsonb_set(q.payload, '{permissions,public}', 'false')
FROM sources s
WHERE s.id = q.source_id AND s.source_type = 'linear'
  AND q.status IN ('pending', 'processing', 'failed')
  AND q.payload #> '{permissions,public}' = 'true';

UPDATE sources SET checkpoint = NULL WHERE source_type = 'linear';

UPDATE sync_runs r
SET checkpoint = NULL
FROM sources s
WHERE s.id = r.source_id AND s.source_type = 'linear' AND r.status = 'running';
