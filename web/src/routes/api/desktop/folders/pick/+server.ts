import { json } from '@sveltejs/kit'
import { z } from 'zod'
import { deviceRepository } from '$lib/server/db/devices'
import { requestPickFolder } from '$lib/server/desktopChannel'
import type { RequestHandler } from './$types'

const bodySchema = z.object({ deviceId: z.string().min(1) })

/** Opens the folder picker in the user's desktop app and returns the folder they shared. */
export const POST: RequestHandler = async ({ locals, request }) => {
    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }
    const body = bodySchema.safeParse(await request.json().catch(() => null))
    if (!body.success) {
        return json({ error: 'Body must be {"deviceId": "..."}' }, { status: 400 })
    }
    const devices = await deviceRepository.listActiveForUser(locals.user.id)
    if (!devices.some((device) => device.id === body.data.deviceId)) {
        return json({ error: 'Device not found' }, { status: 404 })
    }
    const outcome = await requestPickFolder(body.data.deviceId, request.signal)
    if (!outcome.ok) {
        return json({ error: outcome.error }, { status: outcome.status })
    }
    return json({ folder: outcome.folder })
}
