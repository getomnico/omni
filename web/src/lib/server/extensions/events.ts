import type { RequestEvent } from '@sveltejs/kit'
import { createLogger } from '$lib/server/logger'
import { serverExtensions } from './registry'

const logger = createLogger('events')

export type ActorType = 'user' | 'anonymous' | 'system'

export interface Actor {
    type: ActorType
    id: string | null
    email: string | null
    /** Human-readable name of a `system` actor, such as "SCIM: Okta". Unset for other types. */
    label?: string | null
}

export const anonymousActor: Actor = { type: 'anonymous', id: null, email: null }

export function userActor(user: { id: string; email: string }): Actor {
    return { type: 'user', id: user.id, email: user.email }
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

export interface OmniEvents {
    'auth.login': AuthLoginEvent
    'auth.logout': AuthLogoutEvent
    'user.created': UserCreatedEvent
    'user.roleChanged': UserRoleChangedEvent
    'user.activeChanged': UserActiveChangedEvent
    'user.profileChanged': UserProfileChangedEvent
    'apiKey.created': ApiKeyCreatedEvent
    'apiKey.revoked': ApiKeyRevokedEvent
}

export type OmniEventName = keyof OmniEvents

export type OmniEventListener<K extends OmniEventName> = (
    payload: OmniEvents[K],
) => void | Promise<void>

export type OmniEventListeners = { [K in OmniEventName]?: OmniEventListener<K> }

/**
 * Hands the event to every extension listening for it and returns at once.
 * Call it after the work it describes has been committed. Listeners run on a
 * later tick and are never awaited, so a slow or failing listener cannot hold
 * up or fail the request; their errors are logged.
 */
export function emitEvent<K extends OmniEventName>(name: K, payload: OmniEvents[K]): void {
    const listeners = serverExtensions.flatMap((extension) => {
        const listener = extension.on?.[name] as OmniEventListener<K> | undefined
        return listener ? [{ extensionId: extension.id, listener }] : []
    })

    if (listeners.length === 0) {
        logger.info('Event emitted', { event: name, ...payload })
        return
    }

    for (const { extensionId, listener } of listeners) {
        Promise.resolve()
            .then(() => listener(payload))
            .catch((error: unknown) => {
                logger.error('Event listener failed', error, { event: name, extensionId })
            })
    }
}
