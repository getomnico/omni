import type { SyncRun } from '$lib/server/db/schema'
import type { StatusTone } from '$lib/components/app'

export interface SourceBadge {
    tone: StatusTone
    label: string
    tooltip?: string
    spinning?: boolean
}

export interface SourceRowState {
    badge: SourceBadge | null
    meta: string
    muted: boolean
}

export interface SourceRowInput {
    isActive: boolean
    isRevoked: boolean
    syncDisabled: boolean
    health: 'healthy' | 'unhealthy' | undefined
    sync: Pick<
        SyncRun,
        'status' | 'completedAt' | 'documentsScanned' | 'documentsUpdated' | 'errorMessage'
    > | null
    documentCount: number | undefined
    noun: string
    now?: Date
}

const MINUTE = 60
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR

export function formatRelativeTime(value: Date | string, now: Date = new Date()): string {
    const seconds = Math.max(0, Math.round((now.getTime() - new Date(value).getTime()) / 1000))
    if (seconds < MINUTE) return 'just now'
    if (seconds < HOUR) return `${Math.floor(seconds / MINUTE)} min ago`
    if (seconds < DAY) return `${Math.floor(seconds / HOUR)} h ago`
    const days = Math.floor(seconds / DAY)
    return days === 1 ? '1 day ago' : `${days} days ago`
}

export function pluralize(count: number, noun: string): string {
    const formatted = count.toLocaleString()
    if (count !== 1) return `${formatted} ${noun}`
    return `${formatted} ${noun.endsWith('ies') ? `${noun.slice(0, -3)}y` : noun.replace(/s$/, '')}`
}

/**
 * Maps a source and its latest sync run to the badge and meta line of a list row.
 * A healthy source has no badge: the absence of one is the healthy state.
 */
export function sourceRowState(input: SourceRowInput): SourceRowState {
    const { sync, noun, documentCount } = input
    const now = input.now ?? new Date()
    const status = sync?.status.toLowerCase()
    const count = documentCount ? pluralize(documentCount, noun) : null

    if (input.isRevoked) {
        return { badge: { tone: 'neutral', label: 'Revoked' }, meta: 'Access revoked', muted: true }
    }
    if (!input.isActive) {
        return {
            badge: { tone: 'neutral', label: 'Paused' },
            meta: [
                sync?.completedAt
                    ? `Last synced ${formatRelativeTime(sync.completedAt, now)}`
                    : 'Never synced',
                count,
            ]
                .filter(Boolean)
                .join(' · '),
            muted: true,
        }
    }
    if (input.syncDisabled) {
        return { badge: null, meta: 'Actions only · Data is not synced', muted: false }
    }
    if (status === 'running') {
        const scanned = sync?.documentsScanned
        return {
            badge: { tone: 'info', label: 'Syncing', spinning: true },
            meta: scanned ? `Syncing · ${pluralize(scanned, noun)} scanned` : 'Syncing',
            muted: false,
        }
    }
    if (input.health === 'unhealthy' || status === 'failed') {
        return {
            badge: {
                tone: 'danger',
                label: 'Sync failed',
                tooltip: sync?.errorMessage ?? undefined,
            },
            meta: [
                sync?.completedAt
                    ? `Failed ${formatRelativeTime(sync.completedAt, now)}`
                    : 'Failed',
                count,
            ]
                .filter(Boolean)
                .join(' · '),
            muted: false,
        }
    }
    return {
        badge: null,
        meta: [
            sync?.completedAt
                ? `Synced ${formatRelativeTime(sync.completedAt, now)}`
                : 'Never synced',
            count,
        ]
            .filter(Boolean)
            .join(' · '),
        muted: false,
    }
}
