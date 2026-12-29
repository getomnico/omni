import { json } from '@sveltejs/kit'
import { openDeviceChannel } from '$lib/server/desktopChannel'
import type { RequestHandler } from './$types'

const APP_INSTANCE = /^[0-9a-f-]{36}$/

export const GET: RequestHandler = async ({ locals, request }) => {
    if (!locals.desktopDeviceId || !locals.user) {
        return json({ error: 'Device token required' }, { status: 401 })
    }
    const instance = request.headers.get('x-omni-app-instance')
    return openDeviceChannel(
        locals.desktopDeviceId,
        instance !== null && APP_INSTANCE.test(instance) ? instance : null,
    )
}
