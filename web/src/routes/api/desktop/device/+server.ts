import { json } from '@sveltejs/kit'
import { revokeDesktopDevice } from '$lib/server/desktop'
import type { RequestHandler } from './$types'

/** Lets a desktop device sign itself out: revokes its token and ends its sessions. */
export const DELETE: RequestHandler = async ({ locals }) => {
    if (!locals.desktopDeviceId || !locals.user) {
        return json({ error: 'Device token required' }, { status: 401 })
    }
    await revokeDesktopDevice(locals.desktopDeviceId, locals.user.id)
    return new Response(null, { status: 204 })
}
