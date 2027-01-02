import { error, json } from '@sveltejs/kit'
import { z } from 'zod'
import { getSourceById } from '$lib/server/db/sources'
import { changeUserLogin } from '$lib/server/user-logins'
import type { RequestHandler } from './$types'

const bodySchema = z.strictObject({ login: z.record(z.string(), z.string()) })

/** Changes the password of the user's own connection. */
export const PUT: RequestHandler = async (event) => {
    const { params, request, locals } = event
    if (!locals.user) throw error(401, 'Unauthorized')
    const source = await getSourceById(params.sourceId)
    if (!source || source.isDeleted || source.createdBy !== locals.user.id) {
        throw error(404, 'Connection not found')
    }
    const body = bodySchema.safeParse(await request.json().catch(() => null))
    if (!body.success) throw error(400, 'Login is required')

    await changeUserLogin(event, source, body.data.login)
    return json({ success: true })
}
