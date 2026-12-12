import { json } from '@sveltejs/kit'
import {
    MAX_RESULT_BODY_BYTES,
    parseToolResult,
    submitToolResult,
} from '$lib/server/desktopChannel'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ locals, request }) => {
    if (!locals.desktopDeviceId || !locals.user) {
        return json({ error: 'Device token required' }, { status: 401 })
    }

    const text = await request.text()
    if (Buffer.byteLength(text) > MAX_RESULT_BODY_BYTES) {
        return json({ error: 'Result is too large' }, { status: 413 })
    }
    let body: unknown
    try {
        body = JSON.parse(text)
    } catch {
        return json({ error: 'Body must be JSON' }, { status: 400 })
    }
    const parsed = parseToolResult(body)
    if (!parsed.ok) {
        return json({ error: parsed.error }, { status: 400 })
    }

    const outcome = await submitToolResult(locals.desktopDeviceId, parsed.result)
    if (outcome === 'unknown') {
        return json({ error: 'No open request with this id for this device' }, { status: 404 })
    }
    if (outcome === 'already_answered') {
        return json({ error: 'This request was already answered' }, { status: 409 })
    }
    return new Response(null, { status: 202 })
}
