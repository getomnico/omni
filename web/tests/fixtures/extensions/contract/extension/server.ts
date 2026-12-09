import { json, type Handle } from '@sveltejs/kit'
import type { AuthLoginEvent } from '$lib/server/extensions/events'
import type { ChatPageLoadContext, OmniServerExtension } from '$lib/server/extensions/types'
import type { ContractChatData } from './chat-data'

const handle: Handle = async ({ event, resolve }) => {
    if (event.url.pathname !== '/api/extensions/contract/whoami') {
        return resolve(event)
    }
    const user = event.locals.user
    if (!user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }
    return json({ userId: user.id, requestId: event.locals.requestId })
}

function onLogin(event: AuthLoginEvent) {
    if (!event.success) {
        console.warn('Contract extension saw a failed sign-in', {
            method: event.method,
            reason: event.reason,
            attemptedEmail: event.attemptedEmail,
            actorType: event.actor.type,
            ip: event.ip,
        })
    }
}

async function chatPageLoad(ctx: ChatPageLoadContext): Promise<ContractChatData> {
    return { messageCount: ctx.messageIds.length }
}

const extension: OmniServerExtension = {
    id: 'contract',
    handle,
    on: { 'auth.login': onLogin },
    chatPageLoad,
}

export default extension
