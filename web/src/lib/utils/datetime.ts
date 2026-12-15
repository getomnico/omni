import type { UserConfiguration } from '$lib/types/configuration'

const DEFAULT_TIMEZONE = 'UTC'

export type DateInput = Date | string | number | null | undefined
export type TimeZoneInput = string | null | undefined | UserConfiguration

function toDate(value: DateInput): Date | null {
    if (value === null || value === undefined) return null
    const date = value instanceof Date ? value : new Date(value)
    return Number.isNaN(date.getTime()) ? null : date
}

function extractTimeZone(timeZone: TimeZoneInput): string | null | undefined {
    if (typeof timeZone === 'object' && timeZone !== null) return timeZone.timezone
    return timeZone
}

function safeTimeZone(timeZone: TimeZoneInput): string {
    const value = extractTimeZone(timeZone)
    if (!value) return DEFAULT_TIMEZONE
    try {
        new Intl.DateTimeFormat('en-US', { timeZone: value }).format(new Date())
        return value
    } catch {
        return DEFAULT_TIMEZONE
    }
}

export function formatDate(value: DateInput, timeZone?: TimeZoneInput): string {
    const date = toDate(value)
    if (!date) return '-'
    return new Intl.DateTimeFormat('en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        timeZone: safeTimeZone(timeZone),
    }).format(date)
}

/** "2 h ago", "Yesterday", "3 days ago" within a week, an absolute date after that. */
export function formatRelativeDate(
    value: DateInput,
    timeZone?: TimeZoneInput,
    now: Date = new Date(),
): string {
    const date = toDate(value)
    if (!date) return '-'
    const minutes = Math.floor((now.getTime() - date.getTime()) / 60_000)
    if (minutes < 0 || minutes >= 7 * 24 * 60) return formatDate(date, timeZone)
    if (minutes < 1) return 'just now'
    if (minutes < 60) return `${minutes} min ago`
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return `${hours} h ago`
    const days = Math.floor(hours / 24)
    return days === 1 ? 'yesterday' : `${days} days ago`
}

export function formatDateTime(value: DateInput, timeZone?: TimeZoneInput): string {
    const date = toDate(value)
    if (!date) return '-'
    return new Intl.DateTimeFormat('en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
        timeZone: safeTimeZone(timeZone),
    }).format(date)
}

export function formatTime(value: DateInput, timeZone?: TimeZoneInput): string {
    const date = toDate(value)
    if (!date) return '-'
    return new Intl.DateTimeFormat('en-US', {
        hour: 'numeric',
        minute: '2-digit',
        hour12: true,
        timeZone: safeTimeZone(timeZone),
    })
        .format(date)
        .toLowerCase()
}

function calendarDayKey(value: Date, timeZone: string): string {
    const parts = new Intl.DateTimeFormat('en-US', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        timeZone,
    }).formatToParts(value)
    const get = (type: string) => parts.find((part) => part.type === type)?.value ?? ''
    return `${get('year')}-${get('month')}-${get('day')}`
}

export function formatChatTimestamp(value: DateInput, timeZone?: TimeZoneInput): string {
    const date = toDate(value)
    if (!date) return ''

    const zone = safeTimeZone(timeZone)
    const todayKey = calendarDayKey(new Date(), zone)
    const dateKey = calendarDayKey(date, zone)
    if (dateKey === todayKey) return formatTime(date, zone)

    return new Intl.DateTimeFormat('en-US', {
        month: 'short',
        day: 'numeric',
        timeZone: zone,
    }).format(date)
}

const RELATIVE_WINDOW_MS = 7 * 24 * 60 * 60 * 1000

/** "12 min ago" or "Yesterday" within a week, otherwise the plain date. */
export function formatRelativeDate(
    value: DateInput,
    timeZone?: TimeZoneInput,
    now: Date = new Date(),
): string {
    const date = toDate(value)
    if (!date) return '-'
    const elapsed = now.getTime() - date.getTime()
    if (elapsed < 0 || elapsed >= RELATIVE_WINDOW_MS) return formatDate(date, timeZone)

    const minutes = Math.floor(elapsed / 60_000)
    if (minutes < 1) return 'Just now'
    if (minutes < 60) return `${minutes} min ago`
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return `${hours} h ago`

    const zone = safeTimeZone(timeZone)
    const yesterday = new Date(now.getTime() - 24 * 60 * 60 * 1000)
    if (calendarDayKey(date, zone) === calendarDayKey(yesterday, zone)) return 'Yesterday'
    return `${Math.floor(hours / 24)} days ago`
}
