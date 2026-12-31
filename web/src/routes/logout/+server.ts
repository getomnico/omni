import { redirect } from '@sveltejs/kit'
import { deleteSessionTokenCookie, invalidateSession } from '$lib/server/auth.js'
import { revokeDesktopDevice } from '$lib/server/desktop'
import { emitEvent, requestContext, userActor } from '$lib/server/extensions/events'
import type { RequestHandler } from './$types.js'

export const POST: RequestHandler = async (event) => {
    const { cookies, locals } = event
    if (locals.session) {
        await invalidateSession(locals.session)
        // A desktop app would open a new session with its device token, so sign the device out.
        if (locals.session.deviceId && locals.user) {
            await revokeDesktopDevice(locals.session.deviceId, locals.user.id)
        }
        if (locals.user) {
            await emitEvent('auth.logout', {
                ...requestContext(event, userActor(locals.user)),
                userId: locals.user.id,
            })
        }
    }

    deleteSessionTokenCookie(cookies)
    throw redirect(302, '/login')
}
