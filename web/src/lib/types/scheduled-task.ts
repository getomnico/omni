export type TaskSchedule = {
    timezone: string
} & ({ cron: string; runAt: null } | { cron: null; runAt: Date })

export const EMAIL_CHOICES = ['attention', 'every_run', 'never'] as const
export type EmailWhen = (typeof EMAIL_CHOICES)[number]

export const EMAIL_LABELS: Record<EmailWhen, string> = {
    attention: 'If it fails or needs me',
    every_run: 'After every run',
    never: 'Never',
}

export type TaskStatus = 'active' | 'paused'

export type RunStatus =
    | 'queued'
    | 'running'
    | 'waiting'
    | 'completed'
    | 'failed'
    | 'stopped'
    | 'skipped'
    | 'missed'
    | 'expired'

export interface ScheduledTask {
    id: string
    name: string
    instructions: string
    schedule: TaskSchedule
    modelId: string | null
    status: TaskStatus
    emailWhen: EmailWhen
    /** Null once a task that runs once has had its turn. */
    nextRunAt: Date | null
    projectId: string | null
}

export interface ScheduledTaskRun {
    id: string
    taskId: string
    chatId: string | null
    status: RunStatus
    scheduledFor: Date
    error: string | null
}

export interface ScheduledTaskSummary extends ScheduledTask {
    latestRun: ScheduledTaskRun | null
    waitingRun: ScheduledTaskRun | null
}

/** A run with the start of its answer. */
export interface ScheduledTaskRunRow extends ScheduledTaskRun {
    preview: string | null
}

/** What a chat's page knows about the run the chat belongs to. */
export interface ChatPageRun {
    taskId: string
    taskName: string
    timezone: string
    scheduledFor: Date
}
