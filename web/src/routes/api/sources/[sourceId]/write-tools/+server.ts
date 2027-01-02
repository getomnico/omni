import { error, json } from '@sveltejs/kit'
import { getSourceById, setSourceWritesAllowed } from '$lib/server/db/sources'
import { requireOwnerOfUserLogin } from '$lib/server/sources/user-login-guard'
import type { RequestHandler } from './$types'

export const PUT: RequestHandler = async ({ params, request, locals }) => {
    if (!locals.user) throw error(401, 'Unauthorized')
    if (locals.user.role !== 'admin') throw error(403, 'Admin access required')

    const source = await getSourceById(params.sourceId)
    if (!source || source.isDeleted) throw error(404, 'Source not found')
    requireOwnerOfUserLogin(locals.user, source)

    let body: unknown
    try {
        body = await request.json()
    } catch {
        throw error(400, 'Invalid JSON body')
    }
    const allowWriteTools =
        body && typeof body === 'object' && 'allowWriteTools' in body
            ? (body as { allowWriteTools: unknown }).allowWriteTools
            : undefined
    if (typeof allowWriteTools !== 'boolean') {
        throw error(400, 'allowWriteTools must be a boolean')
    }

    await setSourceWritesAllowed(source.id, allowWriteTools)
    return json({ allowWriteTools })
}
