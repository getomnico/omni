import { json } from '@sveltejs/kit'
import { sessionCookieName } from '$lib/server/auth'
import { issueDesktopSession } from '$lib/server/desktop'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ locals }) => {
    if (!locals.desktopDeviceId || !locals.user) {
        return json({ error: 'Device token required' }, { status: 401 })
    }

    const issued = await issueDesktopSession(locals.desktopDeviceId, locals.user.id)
    if (!issued) {
        return json({ error: 'Invalid or revoked device token' }, { status: 401 })
    }
    return json(
        {
            session_token: issued.token,
            expires_at: issued.session.expiresAt.toISOString(),
            cookie_name: sessionCookieName,
        },
        { headers: { 'Cache-Control': 'no-store' } },
    )
}
