import { error, json } from '@sveltejs/kit'
import { z } from 'zod'
import {
    connectUserLogin,
    requireUserLoginConnector,
    saveUserLoginSettings,
} from '$lib/server/user-logins'
import { normalizeServerUrl } from '$lib/user-login'
import type { RequestHandler } from './$types'

const MAX_SERVERS = 50

const settingsSchema = z.strictObject({
    enabled: z.boolean(),
    servers: z.array(z.string().max(2048)).max(MAX_SERVERS),
    confirmedUsers: z.int().min(0).default(0),
})
const connectSchema = z.strictObject({
    server: z.string(),
    login: z.record(z.string(), z.string()),
})

/** Connects the user's own account. */
export const POST: RequestHandler = async (event) => {
    if (!event.locals.user) throw error(401, 'Unauthorized')
    const connector = await requireUserLoginConnector(event.params.connectorId)
    if (!connector.offered) throw error(404, 'App not found')
    const body = connectSchema.safeParse(await event.request.json().catch(() => null))
    if (!body.success) throw error(400, 'Server and login are required')

    const sourceId = await connectUserLogin(event, connector, body.data)
    return json({ sourceId }, { status: 201 })
}

/** Saves whether users may connect, and to which servers. */
export const PUT: RequestHandler = async (event) => {
    if (!event.locals.user) throw error(401, 'Unauthorized')
    if (event.locals.user.role !== 'admin') throw error(403, 'Admin access required')
    const connector = await requireUserLoginConnector(event.params.connectorId)
    const body = settingsSchema.safeParse(await event.request.json().catch(() => null))
    if (!body.success) throw error(400, 'Invalid settings')

    const servers = body.data.servers.map((server) => {
        const url = normalizeServerUrl(server)
        if (!url) throw error(400, `"${server}" is not a valid server address`)
        return url
    })
    if (body.data.enabled && servers.length === 0) throw error(400, 'Add a server first')

    const result = await saveUserLoginSettings(
        event,
        connector,
        { enabled: body.data.enabled, servers: [...new Set(servers)] },
        body.data.confirmedUsers,
    )
    return json(result, { status: result.saved ? 200 : 409 })
}
