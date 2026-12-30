import type { RequestEvent } from '@sveltejs/kit'
import { createLogger } from '$lib/server/logger'
import { serverExtensions } from './registry'
import { withTimeout } from './timeout'

const logger = createLogger('events')

/** How long a caller waits for an `onAwaited` listener. */
export const AWAITED_LISTENER_TIMEOUT_MS = 2000

export type ActorType = 'user' | 'anonymous' | 'system'

export interface Actor {
    type: ActorType
    id: string | null
    email: string | null
    /** Human-readable name of a `system` actor, such as "SCIM: Okta". Unset for other types. */
    label?: string | null
    /** Set when a `user` acted through one of their API keys rather than a session. */
    apiKeyId?: string | null
}

export const anonymousActor: Actor = { type: 'anonymous', id: null, email: null }

export function userActor(user: { id: string; email: string; apiKeyId?: string }): Actor {
    return {
        type: 'user',
        id: user.id,
        email: user.email,
        ...(user.apiKeyId ? { apiKeyId: user.apiKeyId } : {}),
    }
}

/** An integration acting on its own, such as a SCIM connection, rather than a signed-in user. */
export function systemActor(system: { id: string; label: string }): Actor {
    return { type: 'system', id: system.id, email: null, label: system.label }
}

export interface EventContext {
    actor: Actor
    occurredAt: Date
    ip: string | null
    userAgent: string | null
    requestId: string | null
}

export type RequestInfo = Pick<EventContext, 'ip' | 'userAgent' | 'requestId'>

type RequestSource = Pick<RequestEvent, 'request' | 'getClientAddress' | 'locals'>

export function requestInfo(event: RequestSource): RequestInfo {
    return {
        ip: event.getClientAddress(),
        userAgent: event.request.headers.get('user-agent'),
        requestId: event.locals.requestId ?? null,
    }
}

export function requestContext(event: RequestSource, actor: Actor): EventContext {
    return { actor, occurredAt: new Date(), ...requestInfo(event) }
}

export type LoginMethod =
    | 'password'
    | 'google'
    | 'okta'
    | 'entra'
    | 'magic_link'
    | 'passkey'
    | 'sign_in_token'

export type LoginFailureReason =
    | 'method_disabled'
    | 'unknown_user'
    | 'invalid_password'
    | 'account_inactive'
    | 'invalid_token'
    | 'invalid_second_factor'
    | 'domain_not_approved'
    | 'provider_error'
    | 'error'

export type AuthLoginEvent = EventContext &
    (
        | { method: LoginMethod; success: true; userId: string }
        | {
              method: LoginMethod
              success: false
              reason: LoginFailureReason
              /** The email that was tried, when the sign-in method carries one. */
              attemptedEmail: string | null
          }
    )

export interface AuthLogoutEvent extends EventContext {
    userId: string
}

export type UserCreationMethod = 'signup' | 'admin' | 'magic_link' | 'google' | 'okta' | 'entra'

export interface UserCreatedEvent extends EventContext {
    userId: string
    email: string
    role: string
    method: UserCreationMethod
}

export interface UserRoleChangedEvent extends EventContext {
    userId: string
    email: string
    previousRole: string
    role: string
}

export interface UserActiveChangedEvent extends EventContext {
    userId: string
    email: string
    isActive: boolean
}

export type UserProfileField = 'fullName' | 'email'

export interface UserProfileChangedEvent extends EventContext {
    userId: string
    previousEmail: string
    email: string
    changedFields: UserProfileField[]
}

export interface ApiKeyCreatedEvent extends EventContext {
    keyId: string
    userId: string
    name: string
    scope: 'public' | 'user' | 'admin'
    allowedSources: string[] | null
    expiresAt: Date | null
}

export interface ApiKeyRevokedEvent extends EventContext {
    keyId: string
    userId: string
    /** True when the key was deleted rather than only deactivated. */
    deleted: boolean
}

export interface UserDeletedEvent extends EventContext {
    userId: string
    email: string
    role: string
}

/** `admin_reset` gives the user a temporary password; the others are the user's own doing. */
export type PasswordChangeMethod = 'admin_reset' | 'reset_link' | 'self_service'

export interface UserPasswordChangedEvent extends EventContext {
    userId: string
    email: string
    method: PasswordChangeMethod
}

export interface UserTwoFactorResetEvent extends EventContext {
    userId: string
    email: string
}

export type TwoFactorChange =
    | 'authenticator_added'
    | 'authenticator_removed'
    | 'passkey_added'
    | 'passkey_removed'
    | 'recovery_codes_regenerated'

/** A user changed their own two-step verification. An admin's reset is `user.twoFactorReset`. */
export interface UserTwoFactorChangedEvent extends EventContext {
    userId: string
    email: string
    change: TwoFactorChange
    /** Whether two-step verification is on for the user after the change. */
    enabled: boolean
}

export type SettingValue = string | number | boolean | string[] | null

/**
 * One thing that changed. `previous` and `value` are only present for fields that are known not
 * to hold anything secret; for every other field the name is all you get.
 */
export interface FieldChange {
    field: string
    previous?: SettingValue
    value?: SettingValue
}

export interface SourceEvent extends EventContext {
    sourceId: string
    name: string
    sourceType: string
    scope: 'org' | 'user'
}

export interface SourceUpdatedEvent extends SourceEvent {
    changes: FieldChange[]
}

export interface ServiceCredentialsChangedEvent extends EventContext {
    sourceId: string
    provider: string
    action: 'added' | 'updated' | 'removed'
    /** The user whose own credential changed, or null for the source's shared credential. */
    ownerUserId: string | null
    changes: FieldChange[]
}

export interface ConnectorConfigChangedEvent extends EventContext {
    provider: string
    action: 'added' | 'updated'
    changes: FieldChange[]
}

export type ProviderCategory = 'model' | 'embedding' | 'web_search' | 'web_fetch' | 'email'

export interface ProviderChangedEvent extends EventContext {
    category: ProviderCategory
    action: 'added' | 'updated' | 'removed' | 'madeCurrent'
    providerId: string
    name: string
    providerType: string
    changes: FieldChange[]
}

export interface ModelChangedEvent extends EventContext {
    action: 'added' | 'updated' | 'removed'
    /** The id of Omni's record, not the provider's name for the model. */
    modelRecordId: string
    providerId: string
    modelId: string
    changes: FieldChange[]
}

export interface SettingsChangedEvent extends EventContext {
    area: 'authentication' | 'workspace'
    /** The sign-in method or configuration key, e.g. `okta`, `two_factor` or `docling_enabled`. */
    setting: string
    changes: FieldChange[]
}

export interface ChatCreatedEvent extends EventContext {
    chatId: string
    projectId: string | null
    /** Always null since agents became scheduled tasks. Kept while extensions still read it. */
    agentId: null
}

export interface ChatDeletedEvent extends EventContext {
    chatId: string
}

/** A stored document's content was returned to the actor. Never its title or content. */
export interface DocumentOpenedEvent extends EventContext {
    documentId: string
    sourceId: string | null
    sourceType: string | null
    /** `preview` is the in-app preview, `api` is `GET /api/v1/documents/{id}`. */
    via: 'preview' | 'api'
}

/**
 * The user's decision on a tool call that needed approval. Never the call's input. A connector
 * tool's name starts with its app, as in `gmail__send`.
 */
export interface ToolApprovalDecidedEvent extends EventContext {
    chatId: string
    approvalId: string
    toolName: string
    decision: 'approved' | 'denied'
    /** The sub-agent that asked, or null when the chat's own agent did. */
    subagentRunId: string | null
    /** The user also chose to always allow actions like this one. */
    alwaysAllow: boolean
}

export interface OmniEvents {
    'auth.login': AuthLoginEvent
    'auth.logout': AuthLogoutEvent
    'user.created': UserCreatedEvent
    'user.roleChanged': UserRoleChangedEvent
    'user.activeChanged': UserActiveChangedEvent
    'user.profileChanged': UserProfileChangedEvent
    'apiKey.created': ApiKeyCreatedEvent
    'apiKey.revoked': ApiKeyRevokedEvent
    'user.deleted': UserDeletedEvent
    'user.passwordChanged': UserPasswordChangedEvent
    'user.twoFactorReset': UserTwoFactorResetEvent
    'user.twoFactorChanged': UserTwoFactorChangedEvent
    'source.created': SourceEvent
    'source.updated': SourceUpdatedEvent
    'source.disconnected': SourceEvent
    'source.deleted': SourceEvent
    'serviceCredentials.changed': ServiceCredentialsChangedEvent
    'connectorConfig.changed': ConnectorConfigChangedEvent
    'provider.changed': ProviderChangedEvent
    'model.changed': ModelChangedEvent
    'settings.changed': SettingsChangedEvent
    'chat.created': ChatCreatedEvent
    'chat.deleted': ChatDeletedEvent
    'document.opened': DocumentOpenedEvent
    'toolApproval.decided': ToolApprovalDecidedEvent
}

export type OmniEventName = keyof OmniEvents

export type OmniEventListener<K extends OmniEventName> = (
    payload: OmniEvents[K],
) => void | Promise<void>

export type OmniEventListeners = { [K in OmniEventName]?: OmniEventListener<K> }

function listenersFor<K extends OmniEventName>(kind: 'on' | 'onAwaited', name: K) {
    return serverExtensions.flatMap((extension) => {
        const listener = extension[kind]?.[name] as OmniEventListener<K> | undefined
        return listener ? [{ extensionId: extension.id, listener }] : []
    })
}

/**
 * Hands the event to every extension listening for it. Call it after the work it describes has
 * been committed, and await it.
 *
 * `on` listeners run on a later tick and are never awaited. `onAwaited` listeners hold the
 * returned promise until they finish or `AWAITED_LISTENER_TIMEOUT_MS` passes. A listener that
 * fails or times out is logged, and the promise never rejects, so it cannot fail the request.
 */
export async function emitEvent<K extends OmniEventName>(
    name: K,
    payload: OmniEvents[K],
): Promise<void> {
    const background = listenersFor('on', name)
    const awaited = listenersFor('onAwaited', name)

    if (background.length === 0 && awaited.length === 0) {
        logger.info('Event emitted', { event: name, ...payload })
        return
    }

    const failed = (extensionId: string) => (error: unknown) => {
        logger.error('Event listener failed', error, { event: name, extensionId })
    }
    for (const { extensionId, listener } of background) {
        Promise.resolve()
            .then(() => listener(payload))
            .catch(failed(extensionId))
    }
    await Promise.all(
        awaited.map(({ extensionId, listener }) =>
            withTimeout(
                Promise.resolve().then(() => listener(payload)),
                AWAITED_LISTENER_TIMEOUT_MS,
                `${extensionId}'s ${name} listener`,
            ).catch(failed(extensionId)),
        ),
    )
}

export type EventDetails<K extends OmniEventName> = Omit<OmniEvents[K], keyof EventContext>

/**
 * `emitEvent` with the request's user as the actor. It never throws: work that has been done must
 * not be reported as failed because its event couldn't be put together.
 */
export async function emitRequestEvent<K extends OmniEventName>(
    event: RequestSource,
    name: K,
    details: EventDetails<K>,
): Promise<void> {
    try {
        const user = event.locals.user
        const context = requestContext(event, user ? userActor(user) : anonymousActor)
        await emitEvent(name, { ...context, ...details } as OmniEvents[K])
    } catch (error) {
        logger.error('Failed to emit event', error as Error, { event: name })
    }
}
