import type { StatusTone } from '$lib/components/app'
import type { ConnectedAppSync } from '$lib/setup/core-steps'
import { formatNumber } from '$lib/utils/number-format'

export interface SyncStatus {
    meta: string
    /** Only for states someone should notice; a healthy sync has none. */
    badge: { tone: StatusTone; label: string; spinning: boolean } | null
}

function documents(count: number): string {
    return count === 1 ? '1 document' : `${formatNumber(count)} documents`
}

export function syncStatus(sync: ConnectedAppSync): SyncStatus {
    switch (sync.state) {
        case 'waiting':
            return { meta: 'Waiting for its first sync', badge: null }
        case 'running':
            return {
                meta: 'Syncing in the background. You can keep going.',
                badge: { tone: 'info', label: 'Syncing', spinning: true },
            }
        case 'completed':
            return {
                meta:
                    sync.documentsProcessed === null
                        ? 'Synced'
                        : `Synced · ${documents(sync.documentsProcessed)}`,
                badge: null,
            }
        case 'failed':
            return {
                meta: 'Open it in Settings to see why.',
                badge: { tone: 'danger', label: 'Sync failed', spinning: false },
            }
        case 'cancelled':
            return { meta: 'The last sync was stopped', badge: null }
    }
}
