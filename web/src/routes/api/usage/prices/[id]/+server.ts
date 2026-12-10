import { json } from '@sveltejs/kit'
import { env } from '$env/dynamic/private'
import type { RequestHandler } from './$types.js'

export const DELETE: RequestHandler = async ({ params, locals }) => {
    if (!locals.user || locals.user.role !== 'admin') {
        return json({ error: 'Admin access required' }, { status: 403 })
    }

    const response = await fetch(
        `${env.AI_SERVICE_URL}/usage/prices/${encodeURIComponent(params.id)}`,
        { method: 'DELETE' },
    )
    if (!response.ok) {
        return json({ error: 'Failed to remove price override' }, { status: response.status })
    }
    return new Response(null, { status: 204 })
}
