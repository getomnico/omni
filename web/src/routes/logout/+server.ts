import { redirect } from '@sveltejs/kit'
import { deleteSessionTokenCookie, invalidateSession } from '$lib/server/auth.js'
import { emitEvent, requestContext, userActor } from '$lib/server/extensions/events'
import type { RequestHandler } from './$types.js'

export const POST: RequestHandler = async (event) => {
    const { cookies, locals } = event
    if (locals.session) {
        await invalidateSession(locals.session)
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
