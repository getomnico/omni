import { redirect, error } from '@sveltejs/kit'
import { startConnectorOAuth } from '$lib/server/oauth/start'
import type { RequestHandler } from './$types'

export const GET: RequestHandler = async ({ url, locals }) => {
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }
    const { url: authUrl } = await startConnectorOAuth(url.searchParams, locals.user)
    throw redirect(302, authUrl)
}
