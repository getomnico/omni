import type { Handle, HandleServerError, ServerInit } from '@sveltejs/kit'
import { sequence } from '@sveltejs/kit/hooks'
import { redirect } from '@sveltejs/kit'
import * as auth from '$lib/server/auth.js'
import { validateApiKey } from '$lib/server/apiKeys.js'
import { handleDesktopDeviceAuth, isDesktopDeviceRequest } from '$lib/server/desktop.js'
import { rateLimit } from '$lib/server/rateLimit.js'
import { recordUserActivity } from '$lib/server/userActivity.js'
import { Logger } from '$lib/server/logger.js'
import { initTelemetry, withServerSpan, getRequestId } from '$lib/server/telemetry.js'
import { serverExtensions } from '$lib/server/extensions/registry'
import { handleCredentialPages, redactedPath } from '$lib/server/redact.js'
import { building } from '$app/environment'
import { db } from '$lib/server/db'
import { startManagedProviderSync } from '$lib/server/managed-providers'
import { isTwoFactorRequired } from '$lib/server/two-factor'
import { createClientIpResolver } from '$lib/server/clientIp'

// Initialize OpenTelemetry on module load
initTelemetry()

export const init: ServerInit = () => {
    if (!building) startManagedProviderSync(db, process.env)
}

const resolveClientIp = createClientIpResolver(process.env)

// Replaces getClientAddress for everything downstream, extensions included, so logs, sessions and
// rate limits see the client rather than the reverse proxy.
const handleClientIp: Handle = async ({ event, resolve }) => {
    const ip = await resolveClientIp(event.getClientAddress(), event.request.headers)
    event.getClientAddress = () => ip
    return resolve(event)
}

// Keys limited to some sources may only use the routes that check that limit. Chats and
// scheduled tasks read the owner's role from the database, so a limited key of an admin can't use them.
// This takes the matched route, because a path can be spelled in several ways.
function isRouteAllowedForKey(
    routeId: string | null,
    hasSourceLimit: boolean,
    limitedAdmin: boolean,
): boolean {
    const route = routeId ?? ''
    if (hasSourceLimit) return /^\/api\/(v1|documents)\//.test(route)
    if (limitedAdmin) {
        return route.startsWith('/api/') && !/^\/api\/(chat|scheduled-tasks)(\/|$)/.test(route)
    }
    return true
}

// Public pages only take small forms, but the global body limit has to fit file uploads. Without
// this, a few large requests from anyone could use up the server's memory.
const PUBLIC_BODY_LIMIT_BYTES = 256 * 1024

const handlePublicBodyLimit: Handle = async ({ event, resolve }) => {
    const { request } = event
    if (request.body && event.route.id?.startsWith('/(public)/')) {
        const length = request.headers.get('content-length')
        if (length === null) return new Response('Content-Length required', { status: 411 })
        if (!(Number(length) <= PUBLIC_BODY_LIMIT_BYTES)) {
            return new Response('Request body too large', { status: 413 })
        }
    }
    return resolve(event)
}

const handleAuth: Handle = async ({ event, resolve }) => {
    event.locals.desktopDeviceId = null
    const authHeader = event.request.headers.get('authorization')

    if (isDesktopDeviceRequest(event)) {
        return handleDesktopDeviceAuth({ event, resolve })
    }

    // 1. Try API key auth (Authorization: Bearer omni_* or X-API-Key header)
    const xApiKey = event.request.headers.get('x-api-key')
    const apiKeyValue =
        (authHeader?.startsWith('Bearer omni_') ? authHeader.slice(7) : null) || xApiKey

    if (apiKeyValue?.startsWith('omni_')) {
        // Rate limit API key auth attempts per IP (30 attempts per 60s window)
        const ip = event.getClientAddress()
        const rl = await rateLimit(`${ip}:api-key-auth`, 30, 60)
        if (!rl.success) {
            return new Response(JSON.stringify({ error: 'Too many requests' }), {
                status: 429,
                headers: { 'Content-Type': 'application/json' },
            })
        }

        const result = await validateApiKey(apiKeyValue)
        if (result) {
            recordUserActivity(result.user.id)
            const ownedByAdmin = result.user.role === 'admin'
            // Only an admin key without a source limit may use admin routes. Other keys act
            // as a regular user, even when an admin owns them. A source-limited admin key
            // still searches everyone's documents of its source types, through /api/v1.
            const actsAsAdmin = ownedByAdmin && result.scope === 'admin' && !result.allowedSources
            const limitedAdmin = ownedByAdmin && !actsAsAdmin
            if (!isRouteAllowedForKey(event.route.id, !!result.allowedSources, limitedAdmin)) {
                return new Response(
                    JSON.stringify({ error: "This API key can't be used for this request" }),
                    { status: 403, headers: { 'Content-Type': 'application/json' } },
                )
            }
            const role = limitedAdmin ? 'user' : result.user.role
            event.locals.user = { ...result.user, role, apiKeyId: result.keyId }
            event.locals.session = null
            event.locals.apiKeyAllowedSources = result.allowedSources
            // An admin key loses its admin scope when its owner is no longer an admin.
            event.locals.apiKeyScope =
                result.scope === 'admin' && !ownedByAdmin ? 'user' : result.scope
            return resolve(event)
        }
        // Invalid API key on /api/ routes → 401 immediately
        if (event.url.pathname.startsWith('/api/')) {
            return new Response(JSON.stringify({ error: 'Invalid or expired API key' }), {
                status: 401,
                headers: { 'Content-Type': 'application/json' },
            })
        }
        // For non-API routes (browser), fall through to cookie auth
    }

    // 2. Fall through to cookie-based session auth
    const sessionToken = event.cookies.get(auth.sessionCookieName)

    if (!sessionToken) {
        event.locals.user = null
        event.locals.session = null
        event.locals.apiKeyAllowedSources = null
        event.locals.apiKeyScope = null
        return resolve(event)
    }

    const { session, user } = await auth.validateSessionToken(sessionToken)

    if (session && user) {
        recordUserActivity(user.id)
    }
    if (session) {
        auth.setSessionTokenCookie(event.cookies, sessionToken, session.expiresAt)
    } else {
        auth.deleteSessionTokenCookie(event.cookies)
    }

    event.locals.user = user
    event.locals.session = session
    event.locals.apiKeyAllowedSources = null // cookie auth = unrestricted
    event.locals.apiKeyScope = null
    return resolve(event)
}

const handlePasswordChange: Handle = async ({ event, resolve }) => {
    const user = event.locals.user

    if (user && user.mustChangePassword) {
        const isChangePasswordRoute = event.url.pathname === '/change-password'
        const isLogoutRoute = event.url.pathname === '/logout'
        const isApiRoute = event.url.pathname.startsWith('/api/')

        if (!isChangePasswordRoute && !isLogoutRoute && !isApiRoute) {
            throw redirect(302, '/change-password')
        }
    }

    return resolve(event)
}

const TWO_FACTOR_SETUP_PATH = '/settings/security'
const TWO_FACTOR_SETUP_ALLOWED = [TWO_FACTOR_SETUP_PATH, '/change-password', '/logout']

// When an admin requires two-step verification, someone who signed in with a password or magic
// link and has no second factor can only reach the page that sets one up. SSO sign-ins are left
// to the identity provider's own MFA.
const handleTwoFactorRequirement: Handle = async ({ event, resolve }) => {
    const { user, session } = event.locals
    if (!user || !session || session.secondFactor) return resolve(event)
    if (!auth.isLocalSignInMethod(auth.sessionSignInMethod(user, session))) return resolve(event)
    if (!(await isTwoFactorRequired())) return resolve(event)

    const path = event.url.pathname
    if (
        TWO_FACTOR_SETUP_ALLOWED.some(
            (allowed) => path === allowed || path.startsWith(`${allowed}/`),
        )
    ) {
        return resolve(event)
    }
    if (path.startsWith('/api/')) {
        return new Response(JSON.stringify({ error: 'Set up two-step verification first' }), {
            status: 403,
            headers: { 'Content-Type': 'application/json' },
        })
    }
    throw redirect(302, `${TWO_FACTOR_SETUP_PATH}?required=1`)
}

const handleLogging: Handle = ({ event, resolve }) =>
    withServerSpan(event, () => logRequest({ event, resolve }))

const logRequest = async ({ event, resolve }: Parameters<Handle>[0]) => {
    // Use trace ID as request ID if available, otherwise generate new one
    const requestId = getRequestId() || Logger.generateRequestId()
    const logger = new Logger('request').withRequest(requestId, event.locals.user?.id)

    event.locals.requestId = requestId
    event.locals.logger = logger

    const startTime = Date.now()

    logger.info('Request started', {
        method: event.request.method,
        url: redactedPath(event.url),
        userAgent: event.request.headers.get('user-agent'),
        ip: event.getClientAddress(),
        userId: event.locals.user?.id,
        userEmail: event.locals.user?.email,
    })

    const response = await resolve(event)

    const duration = Date.now() - startTime

    logger.info('Request completed', {
        method: event.request.method,
        url: redactedPath(event.url),
        status: response.status,
        duration,
        userId: event.locals.user?.id,
    })

    return response
}

const extensionHandles = serverExtensions.flatMap((extension) =>
    extension.handle ? [extension.handle] : [],
)

export const handle = sequence(
    handleClientIp,
    handleLogging,
    handleCredentialPages,
    handlePublicBodyLimit,
    handleAuth,
    handlePasswordChange,
    handleTwoFactorRequirement,
    ...extensionHandles,
)

export const handleError: HandleServerError = ({ error, event }) => {
    const logger = event.locals.logger || new Logger('error')

    logger.error('Unhandled server error', error as Error, {
        url: redactedPath(event.url),
        method: event.request.method,
        userId: event.locals.user?.id,
        requestId: event.locals.requestId,
    })

    return {
        message: 'Something went wrong',
    }
}
