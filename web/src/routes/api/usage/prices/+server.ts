import { json } from '@sveltejs/kit'
import { env } from '$env/dynamic/private'
import type { RequestHandler } from './$types.js'

export const GET: RequestHandler = async ({ locals }) => {
    if (!locals.user || locals.user.role !== 'admin') {
        return json({ error: 'Admin access required' }, { status: 403 })
    }

    const response = await fetch(`${env.AI_SERVICE_URL}/usage/prices`)
    if (!response.ok) {
        return json({ error: 'Failed to fetch model prices' }, { status: response.status })
    }
    return json(await response.json())
}

export const POST: RequestHandler = async ({ request, locals }) => {
    if (!locals.user || locals.user.role !== 'admin') {
        return json({ error: 'Admin access required' }, { status: 403 })
    }

    const response = await fetch(`${env.AI_SERVICE_URL}/usage/prices`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(await request.json()),
    })
    if (!response.ok) {
        return json({ error: 'Failed to add price override' }, { status: response.status })
    }
    return json(await response.json(), { status: 201 })
}
