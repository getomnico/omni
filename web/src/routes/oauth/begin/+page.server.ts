import { error, isHttpError, redirect, type Cookies } from '@sveltejs/kit'
import { userRepository } from '$lib/server/db/users'
import { startConnectorOAuth } from '$lib/server/oauth/start'
import {
    bindBrowserToState,
    OAUTH_LINK_COOKIE,
    peekStartLinkTicket,
    recordStartLinkResult,
    redeemStartLinkTicket,
    type StartLinkTicket,
} from '$lib/server/oauth/startLink'
import type { Actions, PageServerLoad } from './$types'

const EXPIRED = 'This link has expired or was already used. Start again from Omni.'

// Starts a connector OAuth flow from a one-time link made by POST /api/oauth/start-link, in a
// browser that usually isn't signed in to Omni. The flow saves the account under the link's
// owner, so the person in this browser confirms whose Omni it connects to: otherwise anyone could
// send a colleague a link and collect the colleague's account.

async function ticketOwner(ticket: StartLinkTicket) {
    const user = await userRepository.findById(ticket.userId)
    if (!user || !user.isActive) {
        throw error(403, 'This account cannot connect integrations.')
    }
    return user
}

async function begin(ticketValue: string, url: URL, cookies: Cookies): Promise<never> {
    const ticket = await redeemStartLinkTicket(ticketValue)
    if (!ticket) throw error(410, EXPIRED)
    const user = await ticketOwner(ticket)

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

export const load: PageServerLoad = async ({ url, cookies, locals }) => {
    const ticketValue = url.searchParams.get('ticket')
    const ticket = ticketValue ? await peekStartLinkTicket(ticketValue) : null
    if (!ticketValue || !ticket) throw error(410, EXPIRED)
    const owner = await ticketOwner(ticket)

    if (locals.user) {
        if (locals.user.id !== owner.id) {
            throw error(
                403,
                `This link connects an account to ${owner.email}'s Omni, but you're signed in as ${locals.user.email}.`,
            )
        }
        return begin(ticketValue, url, cookies)
    }
    return { email: owner.email }
}

export const actions: Actions = {
    default: async ({ url, cookies, locals }) => {
        const ticketValue = url.searchParams.get('ticket')
        if (!ticketValue) throw error(410, EXPIRED)
        const ticket = await peekStartLinkTicket(ticketValue)
        if (ticket && locals.user && locals.user.id !== ticket.userId) {
            throw error(403, 'This link is for another Omni account.')
        }
        return begin(ticketValue, url, cookies)
    },
}
