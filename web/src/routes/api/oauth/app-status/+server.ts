import { json, error } from '@sveltejs/kit'
import type { RequestHandler } from './$types'
import { getSourceById } from '$lib/server/db/sources'
import { getOAuthApp } from '$lib/server/oauth/appStatus'

/// Tells the chat sign-in card whether an admin has added the OAuth app that
/// this source needs. Null means that no admin has to add one.
export const GET: RequestHandler = async ({ url, locals }) => {
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }
    const sourceId = url.searchParams.get('source_id')
    if (!sourceId) {
        throw error(400, 'source_id query param is required')
    }
    const source = await getSourceById(sourceId)
    if (
        !source ||
        source.isDeleted ||
        (source.scope === 'user' && source.createdBy !== locals.user.id)
    ) {
        throw error(404, 'Source not found')
    }
    return json(await getOAuthApp(source))
}
