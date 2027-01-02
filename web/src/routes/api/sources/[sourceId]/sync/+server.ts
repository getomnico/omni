import { serviceFetch } from '$lib/server/service-secret'
import { json, error } from '@sveltejs/kit'
import { enforceLimit, LIMITS } from '$lib/server/limits.js'
import type { RequestHandler } from './$types'
import { getConfig } from '$lib/server/config'
import { logger } from '$lib/server/logger'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { supportsDataSync } from '$lib/types'
import { isSyncDisabledConfig } from '$lib/utils/sources'
import { requireOwnerOfUserLogin } from '$lib/server/sources/user-login-guard'
import { getSourceTypeOwner } from '$lib/server/db/connectors'

type SyncMode = 'incremental' | 'full'

async function getSyncMode(request: Request): Promise<SyncMode> {
    const body = await request.json().catch(() => {
        throw error(400, 'Expected JSON request body')
    })
    if (!body || typeof body !== 'object' || Array.isArray(body)) {
        throw error(400, 'Expected JSON object request body')
    }

    const mode = (body as { sync_mode?: unknown }).sync_mode ?? 'incremental'

    if (mode !== 'incremental' && mode !== 'full') {
        throw error(400, 'sync_mode must be "incremental" or "full"')
    }

    return mode
}

function getSyncModeLabel(mode: SyncMode) {
    return mode === 'full' ? 'Full sync' : 'Incremental sync'
}

export const POST: RequestHandler = async ({ params, request, locals }) => {
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }

    const { sourceId } = params

    if (!sourceId) {
        throw error(400, 'Source ID is required')
    }

    const limited = await enforceLimit(LIMITS.syncsPerHour, locals.user.id)
    if (limited) return limited

    try {
        const source = await sourcesRepository.getById(sourceId)
        if (!source || source.isDeleted) {
            throw error(404, 'Source not found')
        }
        requireOwnerOfUserLogin(locals.user, source)
        if (
            locals.user.role !== 'admin' &&
            (source.scope !== 'user' || source.createdBy !== locals.user.id)
        ) {
            throw error(403, 'Admin access required')
        }
        if (!supportsDataSync(source.integrationType)) {
            throw error(400, 'Source does not support data sync')
        }
        // Only pull connectors sync. A push source's data is sent in by an
        // extension, so there is nothing for the connector manager to start.
        const owner = await getSourceTypeOwner(source.sourceType)
        if (owner?.deliveryMode !== 'pull') {
            throw error(400, 'Source does not support data sync')
        }
        if (isSyncDisabledConfig(source.config)) {
            throw error(400, 'Data sync is disabled for this source')
        }

        const mode = await getSyncMode(request)
        const config = getConfig()
        const connectorManagerUrl = config.services.connectorManagerUrl

        // Call connector-manager's mode-aware sync endpoint. Defaults to incremental.
        const syncResponse = await serviceFetch(`${connectorManagerUrl}/sync`, {
            method: 'POST',
            headers: {
                'content-type': 'application/json',
            },
            body: JSON.stringify({
                source_id: sourceId,
                sync_mode: mode,
            }),
        })

        if (!syncResponse.ok) {
            let errorMessage = 'Failed to trigger sync'
            try {
                const errorBody = await syncResponse.json()
                errorMessage = errorBody.error || errorMessage
            } catch {
                // If response isn't JSON, use the text
                errorMessage = (await syncResponse.text()) || errorMessage
            }
            logger.error(`Sync failed for source ${sourceId}`, {
                error: errorMessage,
                status: syncResponse.status,
                syncMode: mode,
            })
            throw error(syncResponse.status, errorMessage)
        }

        const syncResult = await syncResponse.json()

        return json({
            success: true,
            message: `${getSyncModeLabel(mode)} triggered successfully`,
            sourceId,
            syncMode: mode,
            result: syncResult,
        })
    } catch (err) {
        logger.error('Error triggering sync:', err)

        if (err && typeof err === 'object' && 'status' in err) {
            throw err // Re-throw SvelteKit errors
        }

        throw error(500, 'Internal server error')
    }
}
