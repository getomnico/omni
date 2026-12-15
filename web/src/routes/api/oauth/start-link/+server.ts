import { error, json } from '@sveltejs/kit'
import { checkConnectorOAuthStart } from '$lib/server/oauth/start'
import { createStartLink } from '$lib/server/oauth/startLink'
import type { RequestHandler } from './$types'

function parseStartParams(body: unknown): Record<string, string> {
    if (typeof body !== 'object' || body === null || Array.isArray(body)) {
        throw error(400, 'Expected a JSON object of OAuth start parameters')
    }
    const entries = Object.entries(body)
    if (!entries.every(([, value]) => typeof value === 'string')) {
        throw error(400, 'OAuth start parameters must be strings')
    }
    return Object.fromEntries(entries) as Record<string, string>
}

/// Same parameters and checks as GET /api/oauth/start, for a flow that runs in another
/// browser. Returns a one-time link that starts the flow for the signed-in user.
export const POST: RequestHandler = async ({ request, locals }) => {
    if (!locals.user || !locals.session) {
        throw error(401, 'Unauthorized')
    }
    const params = parseStartParams(await request.json().catch(() => null))

    await checkConnectorOAuthStart(new URLSearchParams(params), locals.user)
    const { ticket, linkId } = await createStartLink(locals.user.id, params)

    return json(
        { url: `/oauth/begin?${new URLSearchParams({ ticket })}`, link_id: linkId },
        { headers: { 'Cache-Control': 'no-store' } },
    )
}
