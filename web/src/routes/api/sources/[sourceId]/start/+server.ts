import { error, json } from '@sveltejs/kit'
import { getSourceTypeOwner } from '$lib/server/db/connectors'
import { updateSourceById } from '$lib/server/db/sources'
import { emitSourceUpdated } from '$lib/server/extensions/admin-events'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { supportsDataSync } from '$lib/types'
import { isSyncDisabledConfig } from '$lib/utils/sources'
import type { RequestHandler } from './$types'

/// Turns syncing on for a source and starts the first sync.
export const POST: RequestHandler = async (event) => {
    const { params, locals, fetch } = event
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }

    const source = await sourcesRepository.getById(params.sourceId)
    if (!source || source.isDeleted) {
        throw error(404, 'Source not found')
    }
    // Only admin pages offer this. People's own sources are started from Connections,
    // which first makes sure a Drive source has its folders chosen.
    if (locals.user.role !== 'admin') {
        throw error(403, 'Admin access required')
    }

    // A push source is inactive because it was revoked, which is final.
    const owner = await getSourceTypeOwner(source.sourceType)
    if (
        !supportsDataSync(source.integrationType) ||
        owner?.deliveryMode !== 'pull' ||
        isSyncDisabledConfig(source.config)
    ) {
        throw error(400, "This source can't be started")
    }

    await updateSourceById(source.id, { isActive: true })
    await emitSourceUpdated(event, source)

    // If this fails, the scheduler picks the source up on its next pass.
    const response = await fetch(`/api/sources/${source.id}/sync`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({}),
    })
    if (!response.ok) {
        locals.logger.warn(`Failed to start the first sync for source ${source.id}`, {
            status: response.status,
        })
    }

    return json({ success: true })
}
