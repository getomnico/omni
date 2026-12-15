import type { ConnectedAppSync } from '$lib/setup/core-steps'

export function syncSummary(sync: ConnectedAppSync): string {
    switch (sync.state) {
        case 'waiting':
            return 'Waiting for its first sync.'
        case 'running':
            return 'Syncing now. You can keep going.'
        case 'completed':
            return sync.documentsProcessed === null
                ? 'Synced.'
                : `Synced ${sync.documentsProcessed.toLocaleString()} documents.`
        case 'failed':
            return 'The last sync failed. Open its settings to see why.'
        case 'cancelled':
            return 'The last sync was stopped.'
    }
}
