import { json, error } from '@sveltejs/kit'
import type { RequestHandler } from './$types'
import { db } from '$lib/server/db'
import { sources, serviceCredentials } from '$lib/server/db/schema'
import { and, eq } from 'drizzle-orm'
import { requireOwnerOfUserLogin } from '$lib/server/sources/user-login-guard'
import { emitSourceEvent } from '$lib/server/extensions/admin-events'

export const POST: RequestHandler = async (event) => {
    const { params, locals } = event
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }

    // Only admins can disconnect sources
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
    requireOwnerOfUserLogin(locals.user, source)

    // Delete service credentials for this source
    await db.delete(serviceCredentials).where(eq(serviceCredentials.sourceId, sourceId))

    // Mark source as inactive and deleted
    await db
        .update(sources)
        .set({
            isActive: false,
            isDeleted: true,
            updatedAt: new Date(),
        })
        .where(eq(sources.id, sourceId))
    if (!source.isDeleted) await emitSourceEvent(event, 'source.disconnected', source)

    return json({ success: true })
}
