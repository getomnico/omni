import { json } from '@sveltejs/kit'
import { openDeviceChannel } from '$lib/server/desktopChannel'
import type { RequestHandler } from './$types'

export const GET: RequestHandler = async ({ locals }) => {
    if (!locals.desktopDeviceId || !locals.user) {
        return json({ error: 'Device token required' }, { status: 401 })
    }
    return openDeviceChannel(locals.desktopDeviceId)
}
