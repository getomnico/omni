import type { SyncRun } from '$lib/server/db/schema'
import type { StatusTone } from '$lib/components/app'
import { formatNumber } from './number-format'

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
    /** Why the source can't sync yet: its connector is starting, or isn't running. */
    connectorWait: 'starting' | 'not_running' | null
    /** The source has never synced because syncing was never started. */
    canStart?: boolean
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
    documentCount: number | null
    noun: string
    /** The source's connector isn't running, so it can't sync yet. */
    connectorStopped: boolean
    /** The deployment starts a stopped connector by itself. */
    startsOnDemand: boolean
    /** The source has settings an admin may want before its first sync. */
    hasSyncChoices?: boolean
    createdAt: Date | string
    now?: Date
}

const MINUTE = 60
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR
export const ENABLE_CONNECTORS_DOCS_URL =
    'https://docs.getomni.co/connectors/overview#enabling-connectors'

/// Starting a connector on demand takes a minute or two. After this long,
/// it most likely can't be started.
const CONNECTOR_START_GRACE_SECONDS = 5 * MINUTE

export function formatRelativeTime(value: Date | string, now: Date = new Date()): string {
    const seconds = Math.max(0, Math.round((now.getTime() - new Date(value).getTime()) / 1000))
    if (seconds < MINUTE) return 'just now'
    if (seconds < HOUR) return `${Math.floor(seconds / MINUTE)} min ago`
    if (seconds < DAY) return `${Math.floor(seconds / HOUR)} h ago`
    const days = Math.floor(seconds / DAY)
    return days === 1 ? '1 day ago' : `${days} days ago`
}

export function pluralize(count: number, noun: string): string {
    const formatted = formatNumber(count)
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
        return {
            badge: { tone: 'neutral', label: 'Revoked' },
            meta: 'Access revoked',
            muted: true,
            connectorWait: null,
        }
    }
    // A source that was never started still needs its connector first, unless
    // the deployment starts connectors by itself.
    if (
        input.connectorStopped &&
        !sync &&
        !input.syncDisabled &&
        (input.isActive || !input.startsOnDemand)
    ) {
        const waitedSeconds = (now.getTime() - new Date(input.createdAt).getTime()) / 1000
        if (input.startsOnDemand && waitedSeconds < CONNECTOR_START_GRACE_SECONDS) {
            return {
                badge: { tone: 'info', label: 'Starting', spinning: true },
                meta: 'Waiting for the connector to start',
                muted: false,
                connectorWait: 'starting',
            }
        }
        return {
            badge: {
                tone: 'warning',
                label: 'Not running',
                tooltip: "This app's connector isn't running, so the source can't sync yet.",
            },
            meta: "The connector isn't running",
            muted: false,
            connectorWait: 'not_running',
        }
    }
    if (!input.isActive && !sync && !input.syncDisabled && !input.startsOnDemand) {
        return {
            badge: { tone: 'warning', label: 'Not started' },
            meta: input.hasSyncChoices ? 'Choose what to sync, then start it' : 'Syncing is paused',
            muted: false,
            connectorWait: null,
            canStart: true,
        }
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
            connectorWait: null,
        }
    }
    if (input.syncDisabled) {
        return {
            badge: null,
            meta: 'Actions only · Data is not synced',
            muted: false,
            connectorWait: null,
        }
    }
    if (status === 'running') {
        const scanned = sync?.documentsScanned
        return {
            badge: { tone: 'info', label: 'Syncing', spinning: true },
            meta: scanned ? `Syncing · ${pluralize(scanned, noun)} scanned` : 'Syncing',
            muted: false,
            connectorWait: null,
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
            connectorWait: null,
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
        connectorWait: null,
    }
}
