import { error, isHttpError, redirect } from '@sveltejs/kit'
import { userRepository } from '$lib/server/db/users'
import { startConnectorOAuth } from '$lib/server/oauth/start'
import {
    bindBrowserToState,
    OAUTH_LINK_COOKIE,
    recordStartLinkResult,
    redeemStartLinkTicket,
} from '$lib/server/oauth/startLink'
import type { RequestHandler } from './$types'

/// Starts a connector OAuth flow from a one-time link made by POST /api/oauth/start-link.
/// This browser is not signed in to the workspace; it is only remembered for the callback.
export const GET: RequestHandler = async ({ url, cookies }) => {
    const ticketValue = url.searchParams.get('ticket')
    const ticket = ticketValue ? await redeemStartLinkTicket(ticketValue) : null
    if (!ticket) {
        throw error(410, 'This link has expired or was already used. Start again from Omni.')
    }

    const user = await userRepository.findById(ticket.userId)
    if (!user || !user.isActive) {
        throw error(403, 'This account cannot connect integrations.')
    }

    let authorization
    try {
        authorization = await startConnectorOAuth(new URLSearchParams(ticket.params), user)
    } catch (err) {
        if (isHttpError(err)) {
            await recordStartLinkResult(ticket.linkId, {
                ok: false,
                sourceId: null,
                approvalId: null,
                message: err.body.message,
                location: null,
            })
        }
        throw err
    }

    const browserKey = await bindBrowserToState(
        authorization.stateToken,
        ticket.linkId,
        cookies.get(OAUTH_LINK_COOKIE),
    )
    cookies.set(OAUTH_LINK_COOKIE, browserKey, {
        path: '/api/oauth/callback',
        httpOnly: true,
        sameSite: 'lax',
        secure: url.protocol === 'https:',
        maxAge: 15 * 60,
    })
    throw redirect(302, authorization.url)
}
