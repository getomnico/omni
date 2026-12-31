import { getSourceTypeOwner } from '$lib/server/db/connectors'
import type { Source } from '$lib/server/db/schema'
import { supportsDataSync } from '$lib/types'
import { isSyncDisabledConfig } from '$lib/utils/sources'

/// Whether turning this source on would make it sync. A push source never does:
/// it is inactive only once revoked, which is final.
export async function canTurnOnSync(source: Source): Promise<boolean> {
    if (
        source.isDeleted ||
        !supportsDataSync(source.integrationType) ||
        isSyncDisabledConfig(source.config)
    ) {
        return false
    }
    return (await getSourceTypeOwner(source.sourceType))?.deliveryMode === 'pull'
}
