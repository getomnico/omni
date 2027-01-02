import { EMAIL_LABELS, type EmailWhen, type TaskSchedule } from '$lib/types/scheduled-task'
import type { ApprovalRequiredItem } from '$lib/types/message'
import type { CompactApproval } from '$lib/utils/approval-display'
import { describeSchedule } from '$lib/utils/task-schedule'

/** The parts of a task that an approval card needs. */
export interface TaskInApproval {
    name: string
    timezone: string
}

const ACTIONS: Record<string, string> = {
    create_scheduled_task: 'schedule',
    update_scheduled_task: 'change',
    pause_scheduled_task: 'pause',
    resume_scheduled_task: 'resume',
    run_scheduled_task: 'run',
    delete_scheduled_task: 'delete',
}

export function isScheduledTaskTool(toolName: string): boolean {
    return toolName in ACTIONS
}

/** The task that a call is about, unless it makes a new one. */
export function scheduledTaskId(approval: ApprovalRequiredItem): string | null {
    const { id } = approval.tool_input
    return isScheduledTaskTool(approval.tool_name) && typeof id === 'string' ? id : null
}

const text = (value: unknown) => (typeof value === 'string' && value ? value : null)

function isTimeZone(timezone: string): boolean {
    try {
        Intl.DateTimeFormat('en-US', { timeZone: timezone })
        return true
    } catch {
        return false
    }
}

function describeWhen(input: Record<string, unknown>, timezone: string, now: Date): string | null {
    const cron = text(input.cron)
    if (cron) {
        const schedule: TaskSchedule = { cron, runAt: null, timezone }
        return describeSchedule(schedule, now)
    }
    const runAt = text(input.run_at)
    if (!runAt) return null
    // The time is already the one on a clock in the time zone, so nothing is converted.
    if (/[zZ]$|[+-]\d{2}:?\d{2}$/.test(runAt)) {
        const schedule: TaskSchedule = { cron: null, runAt: new Date(runAt), timezone }
        return describeSchedule(schedule, now)
    }
    const local = new Date(`${runAt}Z`)
    if (Number.isNaN(local.getTime())) return runAt
    return `Once, ${new Intl.DateTimeFormat('en-US', {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
        timeZone: 'UTC',
    }).format(local)}`
}

/** What the card says about a call: names and times in words instead of ids and cron. */
export function describeTaskApproval(
    approval: ApprovalRequiredItem,
    task: TaskInApproval | null,
    userTimezone: string,
    now: Date = new Date(),
): { action: string; details: CompactApproval } {
    const input = approval.tool_input
    const isNew = approval.tool_name === 'create_scheduled_task'
    const verb = ACTIONS[approval.tool_name]
    const name = isNew ? text(input.name) : task?.name
    const action = name ? `${verb} “${name}”` : `${verb} a scheduled task`
    const details: CompactApproval = { inline: [], long: [] }

    const timezone = text(input.timezone) ?? (isNew ? userTimezone : task?.timezone)
    const when = describeWhen(input, timezone && isTimeZone(timezone) ? timezone : 'UTC', now)
    const newName = isNew ? null : text(input.name)
    if (newName) details.inline.push({ label: 'New name', value: newName })
    if (when) details.inline.push({ label: 'When', value: when })
    if (when && timezone) details.inline.push({ label: 'Time zone', value: timezone })
    const emailWhen = text(input.email_when)
    if (emailWhen) {
        const label = EMAIL_LABELS[emailWhen as EmailWhen] ?? emailWhen
        details.inline.push({
            label: 'Email you',
            value: label.toLowerCase().replace('needs me', 'needs you'),
        })
    }
    const instructions = text(input.instructions)
    if (instructions) {
        details.long.push({
            label: isNew ? 'Instructions' : 'New instructions',
            value: instructions,
            alwaysOpen: true,
        })
    }
    if (!isNew && !task) details.inline.push({ label: 'Task', value: String(input.id) })
    return { action, details }
}
