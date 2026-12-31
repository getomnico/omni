-- Things a person asked Omni to do on a schedule. omni-ai is the only writer of both tables.
CREATE TABLE scheduled_tasks (
    id CHAR(26) PRIMARY KEY,
    user_id CHAR(26) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id CHAR(26) REFERENCES projects(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    instructions TEXT NOT NULL,
    cron TEXT,
    run_at TIMESTAMPTZ,
    timezone TEXT NOT NULL,
    model_id CHAR(26) REFERENCES models(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused')),
    email_when TEXT NOT NULL DEFAULT 'attention'
        CHECK (email_when IN ('attention', 'every_run', 'never')),
    next_run_at TIMESTAMPTZ,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT scheduled_tasks_schedule_check CHECK ((cron IS NULL) <> (run_at IS NULL))
);

COMMENT ON COLUMN scheduled_tasks.cron IS 'Read in the time zone of the task. NULL for a task that runs once';
COMMENT ON COLUMN scheduled_tasks.run_at IS 'When a task that runs once is due';
COMMENT ON COLUMN scheduled_tasks.model_id IS 'NULL means Auto';
COMMENT ON COLUMN scheduled_tasks.email_when IS
    'Which scheduled runs the owner gets an email about. attention: those that failed or wait for them';
COMMENT ON COLUMN scheduled_tasks.next_run_at IS 'NULL once a task that runs once has had its turn';
COMMENT ON COLUMN scheduled_tasks.is_deleted IS 'Deleted tasks keep their row, so that their chats stay out of the chat list';

CREATE INDEX idx_scheduled_tasks_user_id ON scheduled_tasks(user_id) WHERE NOT is_deleted;
CREATE INDEX idx_scheduled_tasks_due ON scheduled_tasks(next_run_at)
    WHERE status = 'active' AND NOT is_deleted;

CREATE TRIGGER update_scheduled_tasks_updated_at BEFORE UPDATE ON scheduled_tasks
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- The queue entry of a run is the row in tasks with the same id.
CREATE TABLE scheduled_task_runs (
    id CHAR(26) PRIMARY KEY,
    task_id CHAR(26) NOT NULL REFERENCES scheduled_tasks(id) ON DELETE CASCADE,
    chat_id CHAR(26) REFERENCES chats(id) ON DELETE SET NULL,
    trigger TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual')),
    status TEXT NOT NULL CHECK (
        status IN (
            'queued', 'running', 'waiting',
            'completed', 'failed', 'stopped', 'skipped', 'missed', 'expired'
        )
    ),
    scheduled_for TIMESTAMPTZ NOT NULL,
    error TEXT,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON COLUMN scheduled_task_runs.chat_id IS
    'The chat of the latest try. Its messages and tool calls are the log of the run';
COMMENT ON COLUMN scheduled_task_runs.status IS
    'waiting: needs the owner. expired: was waiting when the next run started. skipped: the run before was still going, or the task could not run any more. missed: Omni was down';

CREATE INDEX idx_scheduled_task_runs_task_id ON scheduled_task_runs(task_id, scheduled_for DESC);
CREATE INDEX idx_scheduled_task_runs_chat_id ON scheduled_task_runs(chat_id) WHERE chat_id IS NOT NULL;
CREATE UNIQUE INDEX idx_scheduled_task_runs_one_active ON scheduled_task_runs(task_id)
    WHERE status IN ('queued', 'running');

-- A run has one chat for each try, and scheduled_task_runs.chat_id is the latest.
ALTER TABLE chats ADD COLUMN scheduled_run_id CHAR(26) REFERENCES scheduled_task_runs(id) ON DELETE SET NULL;
CREATE INDEX idx_chats_scheduled_run_id ON chats(scheduled_run_id) WHERE scheduled_run_id IS NOT NULL;
