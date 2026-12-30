import type { TaskSchedule } from '$lib/types/scheduled-task'

export const WEEKDAYS = [
    'Sunday',
    'Monday',
    'Tuesday',
    'Wednesday',
    'Thursday',
    'Friday',
    'Saturday',
] as const

export const LAST_DAY = 'L'

export type Frequency = 'once' | 'hourly' | 'daily' | 'weekdays' | 'weekly' | 'monthly' | 'custom'

export const FREQUENCY_LABELS: Record<Frequency, string> = {
    once: 'Once',
    hourly: 'Every hour',
    daily: 'Every day',
    weekdays: 'Weekdays',
    weekly: 'Every week',
    monthly: 'Every month',
    custom: 'Custom',
}

/** What the schedule form holds. Dates and times are the ones on a clock in the time zone. */
export interface ScheduleFields {
    frequency: Frequency
    /** HH:MM */
    time: string
    /** YYYY-MM-DD */
    date: string
    weekday: string
    dayOfMonth: string
    timezone: string
    /** Kept as it is while the frequency is custom. */
    cron: string | null
}

export interface ScheduleRequest {
    cron?: string
    localTime?: string
    timezone: string
}

interface CronParts {
    minute: string
    hour: string
    day: string
    month: string
    weekday: string
}

function cronParts(cron: string): CronParts {
    const [minute, hour, day, month, weekday] = cron.trim().split(/\s+/)
    return { minute, hour, day, month, weekday }
}

const isNumber = (field: string) => /^\d+$/.test(field)

function clock(hour: number, minute: number): string {
    return new Intl.DateTimeFormat('en-US', {
        hour: 'numeric',
        minute: '2-digit',
        timeZone: 'UTC',
    }).format(Date.UTC(2000, 0, 1, hour, minute))
}

function join(items: string[]): string {
    if (items.length < 2) return items.join('')
    return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}

function ordinal(day: number): string {
    const suffix = { one: 'st', two: 'nd', few: 'rd', other: 'th', zero: 'th', many: 'th' }
    return `${day}${suffix[new Intl.PluralRules('en-US', { type: 'ordinal' }).select(day)]}`
}

function describeDays({ day, month, weekday }: CronParts): string | null {
    if (month !== '*') return null
    if (day === '*' && weekday === '*') return 'Every day'
    if (day === '*') {
        if (weekday === '1-5') return 'Weekdays'
        if (weekday === '0,6' || weekday === '6,0') return 'Weekends'
        const days = weekday.split(',')
        if (!days.every((d) => /^[0-7]$/.test(d))) return null
        return join(days.map((d) => `${WEEKDAYS[Number(d) % 7]}s`))
    }
    if (weekday !== '*') return null
    if (day.toUpperCase() === LAST_DAY) return 'Last day of the month'
    if (day === '1') return 'First day of the month'
    return isNumber(day) ? `${ordinal(Number(day))} of the month` : null
}

function describeCron(cron: string): string {
    const parts = cronParts(cron)
    const { minute, hour } = parts
    const days = describeDays(parts)
    if (days !== null && isNumber(minute)) {
        const everyHours = /^\*(?:\/(\d+))?$/.exec(hour)
        if (everyHours && days === 'Every day') {
            const past = minute === '0' ? '' : ` at ${minute} minutes past`
            const step = Number(everyHours[1] ?? 1)
            return `${step === 1 ? 'Every hour' : `Every ${step} hours`}${past}`
        }
        const hours = hour.split(',')
        if (hours.every(isNumber)) {
            return `${days} at ${join(hours.map((h) => clock(Number(h), Number(minute))))}`
        }
    }
    return `Custom schedule (${cron})`
}

function dayInZone(date: Date, timeZone: string): string {
    return new Intl.DateTimeFormat('en-CA', { timeZone }).format(date)
}

function timeInZone(date: Date, timeZone: string): string {
    return new Intl.DateTimeFormat('en-US', {
        hour: 'numeric',
        minute: '2-digit',
        timeZone,
    }).format(date)
}

/** "today", "tomorrow", "yesterday", or a date such as "Fri, Dec 25". */
function dayName(date: Date, timeZone: string, now: Date): string {
    const day = dayInZone(date, timeZone)
    const daysAway = Math.round(
        (Date.parse(day) - Date.parse(dayInZone(now, timeZone))) / (24 * 60 * 60 * 1000),
    )
    if (daysAway === 0) return 'today'
    if (daysAway === 1) return 'tomorrow'
    if (daysAway === -1) return 'yesterday'
    return new Intl.DateTimeFormat('en-US', {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        year: day.slice(0, 4) === dayInZone(now, timeZone).slice(0, 4) ? undefined : 'numeric',
        timeZone,
    }).format(date)
}

const capitalized = (text: string) => text[0].toUpperCase() + text.slice(1)

export function describeSchedule(schedule: TaskSchedule, now: Date = new Date()): string {
    if (schedule.cron !== null) return describeCron(schedule.cron)
    const day = dayName(schedule.runAt, schedule.timezone, now)
    const on = /^[A-Z]/.test(day) ? `on ${day}` : day
    return `Once, ${on} at ${timeInZone(schedule.runAt, schedule.timezone)}`
}

export function describeNextRun(nextRunAt: Date, timeZone: string, now: Date = new Date()): string {
    const day = dayName(nextRunAt, timeZone, now)
    return day === 'today' ? `Next run at ${timeInZone(nextRunAt, timeZone)}` : `Next run ${day}`
}

/** "Yesterday at 8:00 AM" */
export function describeRunTime(date: Date, timeZone: string, now: Date = new Date()): string {
    return `${capitalized(dayName(date, timeZone, now))} at ${timeInZone(date, timeZone)}`
}

export function describeWaiting(since: Date, timeZone: string, now: Date = new Date()): string {
    return `Waiting since ${dayName(since, timeZone, now)}`
}

/** "America/New_York" is "New York time". */
export function timeZoneName(timeZone: string): string {
    if (!timeZone.includes('/') || timeZone.startsWith('Etc/')) return timeZone
    return `${timeZone.slice(timeZone.lastIndexOf('/') + 1).replaceAll('_', ' ')} time`
}

const twoDigits = (value: string | number) => String(value).padStart(2, '0')

export function newScheduleFields(timezone: string, now: Date = new Date()): ScheduleFields {
    const tomorrow = new Date(now.getTime() + 24 * 60 * 60 * 1000)
    return {
        frequency: 'weekdays',
        time: '08:00',
        date: dayInZone(tomorrow, timezone),
        weekday: '1',
        dayOfMonth: '1',
        timezone,
        cron: null,
    }
}

export function scheduleFields(schedule: TaskSchedule, now: Date = new Date()): ScheduleFields {
    const fields = newScheduleFields(schedule.timezone, now)
    if (schedule.cron === null) {
        const time = new Intl.DateTimeFormat('en-GB', {
            hour: '2-digit',
            minute: '2-digit',
            timeZone: schedule.timezone,
        }).format(schedule.runAt)
        const date = dayInZone(schedule.runAt, schedule.timezone)
        return { ...fields, frequency: 'once', time, date }
    }

    fields.cron = schedule.cron
    const { minute, hour, day, month, weekday } = cronParts(schedule.cron)
    const custom: ScheduleFields = { ...fields, frequency: 'custom' }
    if (!isNumber(minute) || month !== '*') return custom
    if (hour === '*' && day === '*' && weekday === '*') {
        return { ...fields, frequency: 'hourly', time: `08:${twoDigits(minute)}` }
    }
    if (!isNumber(hour)) return custom
    fields.time = `${twoDigits(hour)}:${twoDigits(minute)}`
    if (day === '*') {
        if (weekday === '*') return { ...fields, frequency: 'daily' }
        if (weekday === '1-5') return { ...fields, frequency: 'weekdays' }
        if (/^[0-7]$/.test(weekday)) {
            return { ...fields, frequency: 'weekly', weekday: String(Number(weekday) % 7) }
        }
    } else if (weekday === '*' && dayOfMonthOptions().some(({ value }) => value === day)) {
        return { ...fields, frequency: 'monthly', dayOfMonth: day }
    }
    return { ...custom, time: fields.time }
}

export function scheduleRequest(fields: ScheduleFields): ScheduleRequest {
    const { frequency, timezone } = fields
    const [hour, minute] = fields.time.split(':').map(Number)
    const cron = (rest: string) => ({ cron: `${minute} ${rest}`, timezone })
    switch (frequency) {
        case 'once':
            return { localTime: `${fields.date}T${fields.time}`, timezone }
        case 'hourly':
            return cron('* * * *')
        case 'daily':
            return cron(`${hour} * * *`)
        case 'weekdays':
            return cron(`${hour} * * 1-5`)
        case 'weekly':
            return cron(`${hour} * * ${fields.weekday}`)
        case 'monthly':
            return cron(`${hour} ${fields.dayOfMonth} * *`)
        case 'custom':
            if (fields.cron === null) throw new Error('A custom schedule needs a cron expression')
            return { cron: fields.cron, timezone }
    }
}

/** Days every month has, and the last one. */
export function dayOfMonthOptions(): { value: string; label: string }[] {
    const days = Array.from({ length: 28 }, (_, index) => ({
        value: String(index + 1),
        label: ordinal(index + 1),
    }))
    return [...days, { value: LAST_DAY, label: 'Last day' }]
}

/** One line of plain text from an answer written in Markdown. */
export function plainPreview(markdown: string, maxLength = 160): string {
    const text = markdown
        .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
        .replace(/^\s*(?:#{1,6}|>|[-*+]|\d+\.)\s+/gm, '')
        .replace(/[*`~]+|__/g, '')
        .replace(/\s+/g, ' ')
        .trim()
    return text.length > maxLength ? `${text.slice(0, maxLength).trimEnd()}…` : text
}
