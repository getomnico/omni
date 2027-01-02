import { describe, expect, it } from 'vitest'
import { describeTaskApproval, scheduledTaskId } from './scheduled-task-tool'

const NOW = new Date('2026-12-29T20:00:00Z')
const call = (tool_name: string, tool_input: Record<string, unknown>) => ({
    approval_id: 'a',
    tool_call_id: 't',
    tool_name,
    tool_input,
    review_reason: null,
    can_always_allow: false,
})
const describeCall = (
    name: string,
    input: Record<string, unknown>,
    task: { name: string; timezone: string } | null = null,
) => describeTaskApproval(call(name, input), task, 'America/New_York', NOW)

describe('describeTaskApproval', () => {
    it('shows a new task with its full instructions and the time zone it will use', () => {
        const instructions = 'Go through my calendar. '.repeat(40)
        const { action, details } = describeCall('create_scheduled_task', {
            name: 'Morning brief',
            instructions,
            cron: '0 8 * * 1-5',
        })
        expect(action).toBe('schedule “Morning brief”')
        expect(details.inline).toEqual([
            { label: 'When', value: 'Weekdays at 8:00 AM' },
            { label: 'Time zone', value: 'America/New_York' },
        ])
        expect(details.long).toEqual([
            { label: 'Instructions', value: instructions, alwaysOpen: true },
        ])
    })

    it('shows a single local time as it was given', () => {
        const { details } = describeCall('create_scheduled_task', {
            name: 'Renewal',
            instructions: 'Remind me.',
            run_at: '2027-01-05T23:30',
            timezone: 'Asia/Tokyo',
        })
        expect(details.inline[0].value).toBe('Once, Tue, Jan 5, 2027, 11:30 PM')
    })

    it("names the task that changes, and reads the new time in the task's time zone", () => {
        const { action, details } = describeCall(
            'update_scheduled_task',
            { id: 'x', cron: '30 7 * * *', email_when: 'every_run' },
            { name: 'Morning brief', timezone: 'Europe/Berlin' },
        )
        expect(action).toBe('change “Morning brief”')
        expect(details.inline).toEqual([
            { label: 'When', value: 'Every day at 7:30 AM' },
            { label: 'Time zone', value: 'Europe/Berlin' },
            { label: 'Email you', value: 'after every run' },
        ])
    })

    it('falls back to the id while the task is unknown', () => {
        const { action, details } = describeCall('delete_scheduled_task', { id: 'x' })
        expect(action).toBe('delete a scheduled task')
        expect(details.inline).toEqual([{ label: 'Task', value: 'x' }])
    })
})

it('finds the task a call is about', () => {
    expect(scheduledTaskId(call('run_scheduled_task', { id: 'x' }))).toBe('x')
    expect(scheduledTaskId(call('pause_scheduled_task', { id: 'x' }))).toBe('x')
    expect(scheduledTaskId(call('create_scheduled_task', {}))).toBeNull()
    expect(scheduledTaskId(call('gmail__delete', { id: 'x' }))).toBeNull()
})
