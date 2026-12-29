import { error, json } from '@sveltejs/kit'
import { updateSourceById } from '$lib/server/db/sources'
import { emitSourceUpdated } from '$lib/server/extensions/admin-events'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { canTurnOnSync } from '$lib/server/sources/can-sync'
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
    if (locals.user.role !== 'admin') {
        throw error(403, 'Admin access required')
    }

    // People's own sources are started from Connections, which first makes sure
    // a Drive source has its folders chosen.
    if (source.scope !== 'org' || !(await canTurnOnSync(source))) {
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
