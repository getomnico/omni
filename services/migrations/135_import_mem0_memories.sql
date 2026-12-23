-- Carry mem0's user memories over into `memories` as notes, once. A no-op where
-- the mem0 schema holds no tables. Agent memories are not carried over. The
-- mem0 schema itself stays, so that a rollback still finds its data.

CREATE FUNCTION pg_temp.ulid(at TIMESTAMPTZ) RETURNS TEXT
LANGUAGE sql VOLATILE AS $$
    SELECT string_agg(
        substr(
            '0123456789ABCDEFGHJKMNPQRSTVWXYZ',
            1 + CASE
                    WHEN i <= 10 THEN
                        ((floor(extract(epoch FROM at) * 1000)::bigint >> (5 * (10 - i))) & 31)::int
                    ELSE floor(random() * 32)::int
                END,
            1
        ),
        '' ORDER BY i
    )
    FROM generate_series(1, 26) AS i
$$;

CREATE TEMPORARY TABLE mem0_import (
    user_id VARCHAR(26) NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
) ON COMMIT DROP;

DO $$
DECLARE
    source_table TEXT;
    entry RECORD;
    base_subject TEXT;
    new_subject TEXT;
    suffix INT;
BEGIN
    -- mem0 made one table per embedding model, so there can be several.
    FOR source_table IN
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'mem0' AND tablename LIKE 'mem0\_memories%'
    LOOP
        EXECUTE format(
            $query$
            INSERT INTO mem0_import (user_id, content, created_at, updated_at)
            SELECT u.id,
                   left(btrim(m.payload->>'data', E' \t\r\n'), 2000),
                   -- mem0 can store a null date, which must not block an upgrade.
                   COALESCE((m.payload->>'created_at')::timestamptz, (m.payload->>'updated_at')::timestamptz, NOW()),
                   COALESCE((m.payload->>'updated_at')::timestamptz, (m.payload->>'created_at')::timestamptz, NOW())
            FROM mem0.%I m
            JOIN users u ON m.payload->>'user_id' = 'user:' || u.id
            WHERE btrim(m.payload->>'data', E' \t\r\n') <> ''
            $query$,
            source_table
        );
    END LOOP;

    FOR entry IN
        WITH distinct_entries AS (
            SELECT DISTINCT ON (user_id, content) user_id, content, created_at, updated_at
            FROM mem0_import
            ORDER BY user_id, content, created_at DESC
        ),
        ranked AS (
            SELECT *, row_number() OVER (PARTITION BY user_id ORDER BY created_at DESC) AS position
            FROM distinct_entries
        )
        SELECT r.* FROM ranked r
        -- A user holds at most 500 notes of their own, counting any saved already.
        WHERE r.position <= 500 - (
            SELECT count(*) FROM memories e
            WHERE e.user_id = r.user_id AND e.scope = 'user' AND e.kind = 'note'
        )
        ORDER BY r.user_id, r.created_at
    LOOP
        -- A subject is a single line without control or invisible characters.
        base_subject := btrim(left(btrim(regexp_replace(
            regexp_replace(entry.content, '[­؜᠎​-‏‪-‮⁠-⁤⁦-⁯-﻿￹-￻\U000E0001-\U000E007F]', '', 'g'),
            '[[:space:][:cntrl:]]+', ' ', 'g'
        )), 80));
        IF base_subject = '' THEN
            base_subject := 'Imported memory';
        END IF;

        new_subject := base_subject;
        suffix := 1;
        WHILE EXISTS (
            SELECT 1 FROM memories e
            WHERE e.user_id = entry.user_id AND e.scope = 'user' AND e.project_id IS NULL
              AND e.kind = 'note' AND lower(e.subject) = lower(new_subject)
        ) LOOP
            suffix := suffix + 1;
            new_subject := base_subject || ' (' || suffix || ')';
        END LOOP;

        INSERT INTO memories (
            id, user_id, scope, created_by, updated_by, kind, subject, content,
            source, created_at, updated_at
        ) VALUES (
            pg_temp.ulid(entry.created_at), entry.user_id, 'user', entry.user_id, entry.user_id,
            'note', new_subject, entry.content, 'import', entry.created_at, entry.updated_at
        );
    END LOOP;
END
$$;

DROP FUNCTION pg_temp.ulid(TIMESTAMPTZ);

-- Memory is now either on or off.
UPDATE configuration
SET value = jsonb_build_object('value', 'on'), updated_at = NOW()
WHERE key IN ('memory_mode_default', 'memory_mode')
  -- Stored as {"value": ...}, {"mode": ...} or a bare string.
  AND lower(COALESCE(value->>'value', value->>'mode', value #>> '{}')) IN ('chat', 'full');
