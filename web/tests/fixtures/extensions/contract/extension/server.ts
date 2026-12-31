import { json, type Handle } from '@sveltejs/kit'
import {
    requestInfo,
    systemActor,
    userActor,
    type AuthLoginEvent,
    type OmniEvents,
} from '$lib/server/extensions/events'
import type { ChatPageLoadContext, OmniServerExtension } from '$lib/server/extensions/types'
import {
    createUser,
    setUserActive,
    UserEmailTakenError,
    UserNotFoundError,
} from '$lib/server/users'
import {
    createPushSource,
    deletePushSource,
    revokePushSource,
    completeOpenRuns,
    pushPersonEvents,
    PushSourceNotFoundError,
    type PersonSyncRecord,
} from '$lib/server/sources/push-sources'
import { registerPushConnector } from '$lib/server/db/connectors'
import type { ContractChatData } from './chat-data'

const handle: Handle = async ({ event, resolve }) => {
    const { pathname } = event.url
    if (pathname === '/api/extensions/contract/whoami') {
        const user = event.locals.user
        if (!user) {
            return json({ error: 'Unauthorized' }, { status: 401 })
        }
        return json({ userId: user.id, requestId: event.locals.requestId })
    }

    const deactivate = pathname.match(/^\/api\/extensions\/contract\/users\/([^/]+)\/deactivate$/)
    if (deactivate && event.request.method === 'POST') {
        const user = event.locals.user
        if (user?.role !== 'admin') {
            return json({ error: 'Forbidden' }, { status: 403 })
        }
        try {
            const updated = await setUserActive({
                userId: deactivate[1],
                isActive: false,
                actor: userActor(user),
                request: requestInfo(event),
            })
            return json({ userId: updated.id, isActive: updated.isActive })
        } catch (err) {
            if (err instanceof UserNotFoundError) {
                return json({ error: 'User not found' }, { status: 404 })
            }
            throw err
        }
    }

    if (pathname === '/api/extensions/contract/provision' && event.request.method === 'POST') {
        if (event.locals.user?.role !== 'admin') {
            return json({ error: 'Forbidden' }, { status: 403 })
        }
        try {
            const created = await createUser({
                email: 'provisioned@example.com',
                role: 'user',
                method: 'admin',
                actor: systemActor({
                    id: 'contract-connection',
                    label: 'Contract: directory sync',
                }),
                request: requestInfo(event),
            })
            return json({ userId: created.id })
        } catch (err) {
            if (err instanceof UserEmailTakenError) {
                return json({ error: 'Email taken' }, { status: 409 })
            }
            throw err
        }
    }

    if (pathname === '/api/extensions/contract/directory' && event.request.method === 'POST') {
        const user = event.locals.user
        if (user?.role !== 'admin') {
            return json({ error: 'Forbidden' }, { status: 403 })
        }
        await registerPushConnector({
            id: 'contract_directory',
            displayName: 'Contract directory',
            sourceTypes: [{ slug: 'contract_directory' }],
        })
        const source = await createPushSource({
            name: 'Contract: directory',
            sourceType: 'contract_directory',
            config: { vendor: 'contract' },
            actor: userActor(user),
        })
        const person: PersonSyncRecord = {
            external_id: 'contract-1',
            email: 'directory@example.com',
            display_name: 'Directory Person',
            department: 'Engineering',
            is_active: true,
            directory_tier: 'identity_provider',
        }
        try {
            await pushPersonEvents(source.id, { upserts: [person] })
            await pushPersonEvents(source.id, { deletedEmails: [person.email] })
            await completeOpenRuns()
            await revokePushSource(source.id, {
                actor: userActor(user),
                request: requestInfo(event),
            })
        } finally {
            await deletePushSource(source.id, { actor: userActor(user) }).catch((err: unknown) => {
                if (!(err instanceof PushSourceNotFoundError)) throw err
            })
        }
        return json({ sourceId: source.id })
    }

    return resolve(event)
}

function onLogin(event: AuthLoginEvent) {
    if (!event.success) {
        console.warn('Contract extension saw a failed sign-in', {
            method: event.method,
            reason: event.reason,
            attemptedEmail: event.attemptedEmail,
            actorType: event.actor.type,
            actorLabel: event.actor.label,
            ip: event.ip,
        })
    }
}

async function onSettingsChanged(event: OmniEvents['settings.changed']) {
    console.info('Contract extension saw a settings change', {
        setting: `${event.area}.${event.setting}`,
        fields: event.changes.map((change) => change.field),
        apiKeyId: event.actor.apiKeyId,
    })
}

async function onProviderChanged(event: OmniEvents['provider.changed']) {
    console.info('Contract extension saw a provider change', {
        category: event.category,
        action: event.action,
        name: event.name,
    })
}

async function chatPageLoad(ctx: ChatPageLoadContext): Promise<ContractChatData> {
    return { messageCount: ctx.messageIds.length }
}

const extension: OmniServerExtension = {
    id: 'contract',
    handle,
    on: { 'auth.login': onLogin },
    onAwaited: {
        'settings.changed': onSettingsChanged,
        'provider.changed': onProviderChanged,
    },
    chatPageLoad,
}

export default extension
