import { json, error } from '@sveltejs/kit'
import type { RequestHandler } from './$types'
import { db } from '$lib/server/db'
import { sources } from '$lib/server/db/schema'
import { eq } from 'drizzle-orm'
import {
    cancelRunningSyncs,
    markSourcesDeleted,
    revokeSourceOAuthClient,
} from '$lib/server/sources/delete'
import { logger } from '$lib/server/logger'
import { isSyncDisabledConfig } from '$lib/utils/sources'
import {
    isValidSyncIntervalSeconds,
    MAX_SYNC_INTERVAL_SECONDS,
    MIN_SYNC_INTERVAL_SECONDS,
} from '$lib/utils/sync-interval'
import { emitSourceEvent, emitSourceUpdated } from '$lib/server/extensions/admin-events'

export const PATCH: RequestHandler = async (event) => {
    const { params, request, locals } = event
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }

    if (locals.user.role !== 'admin') {
        throw error(403, 'Admin access required')
    }

    const sourceId = params.sourceId

    const source = await db.query.sources.findFirst({
        where: eq(sources.id, sourceId),
    })

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (isSyncDisabledConfig(source.config)) {
        throw error(400, 'Sync interval cannot be configured for this source')
    }

    let body: unknown
    try {
        body = await request.json()
    } catch {
        throw error(400, 'Invalid JSON body')
    }

    const syncIntervalSeconds =
        body && typeof body === 'object' && 'syncIntervalSeconds' in body
            ? (body as { syncIntervalSeconds: unknown }).syncIntervalSeconds
            : undefined

    if (!isValidSyncIntervalSeconds(syncIntervalSeconds)) {
        throw error(
            400,
            `syncIntervalSeconds must be a positive integer between ${MIN_SYNC_INTERVAL_SECONDS} and ${MAX_SYNC_INTERVAL_SECONDS}`,
        )
    }

    const [updatedSource] = await db
        .update(sources)
        .set({
            syncIntervalSeconds,
            updatedAt: new Date(),
        })
        .where(eq(sources.id, sourceId))
        .returning({ syncIntervalSeconds: sources.syncIntervalSeconds })
    await emitSourceUpdated(event, source)

    return json({ syncIntervalSeconds: updatedSource.syncIntervalSeconds })
}

export const DELETE: RequestHandler = async (event) => {
    const { params, locals, url } = event
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }

    const sourceId = params.sourceId

    const source = await db.query.sources.findFirst({
        where: eq(sources.id, sourceId),
    })

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (locals.user.role !== 'admin' && source.createdBy !== locals.user.id) {
        throw error(403, 'Admin access required')
    }

    await cancelRunningSyncs(sourceId)

    if (url.searchParams.get('revoke_oauth_client') !== 'false') {
        try {
            await revokeSourceOAuthClient(source)
        } catch (err) {
            logger.warn(`Failed to revoke the source OAuth client for ${sourceId}`, err)
            throw error(
                502,
                'The OAuth provider is unavailable to revoke its client; try deleting the source again, or delete with ?revoke_oauth_client=false to keep the registered client',
            )
        }
    }

    await db.transaction((tx) => markSourcesDeleted(tx, [sourceId]))
    if (!source.isDeleted) await emitSourceEvent(event, 'source.deleted', source)

    return json({ success: true })
}
