import { json } from '@sveltejs/kit'
import { parseRoots, setDeviceRoots } from '$lib/server/desktopChannel'
import type { RequestHandler } from './$types'

export const PUT: RequestHandler = async ({ locals, request }) => {
    if (!locals.desktopDeviceId || !locals.user) {
        return json({ error: 'Device token required' }, { status: 401 })
    }

    let body: unknown
    try {
        body = await request.json()
    } catch {
        return json({ error: 'Body must be JSON' }, { status: 400 })
    }
    const parsed = parseRoots(body)
    if (!parsed.ok) {
        return json({ error: parsed.error }, { status: 400 })
    }

    await setDeviceRoots(locals.desktopDeviceId, parsed.roots)
    return new Response(null, { status: 204 })
}
