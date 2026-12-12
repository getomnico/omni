import { error, json } from '@sveltejs/kit'
import { getStartLinkStatus } from '$lib/server/oauth/startLink'
import type { RequestHandler } from './$types'

export const GET: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }
    const status = await getStartLinkStatus(params.linkId, locals.user.id)
    if (!status) {
        throw error(404, 'Link not found')
    }
    return json(status, { headers: { 'Cache-Control': 'no-store' } })
}
