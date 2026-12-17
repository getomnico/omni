import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Handle, RequestEvent } from '@sveltejs/kit'
import type { OmniServerExtension } from '$lib/server/extensions/types'

const { extensions, sessionUser, recordUserActivity, validateApiKey } = vi.hoisted(() => ({
    recordUserActivity: vi.fn(),
    validateApiKey: vi.fn(),
    extensions: [] as OmniServerExtension[],
    sessionUser: {
        id: 'user-1',
        email: 'user@example.com',
        role: 'user',
        isActive: true,
        mustChangePassword: false,
    },
}))

// SvelteKit's own sequence() needs the runtime's request store; this one keeps the same order.
vi.mock('@sveltejs/kit/hooks', () => ({
    sequence:
        (...handlers: Handle[]): Handle =>
        ({ event, resolve }) => {
            const run = (i: number, e: RequestEvent): ReturnType<Handle> =>
                i === handlers.length
                    ? resolve(e)
                    : handlers[i]({ event: e, resolve: (next) => run(i + 1, next) })
            return run(0, event)
        },
}))
vi.mock('$lib/server/extensions/registry', () => ({ serverExtensions: extensions }))
vi.mock('$app/environment', () => ({
    building: false,
    dev: false,
    browser: false,
    version: 'test',
}))
vi.mock('$lib/server/db', () => ({ db: {} }))
vi.mock('$lib/server/managed-providers', () => ({ startManagedProviderSync: vi.fn() }))
vi.mock('$lib/server/telemetry.js', () => ({
    initTelemetry: vi.fn(),
    withServerSpan: (_event: unknown, handle: () => Promise<Response>) => handle(),
    getRequestId: () => 'req-1',
}))
vi.mock('$lib/server/apiKeys.js', () => ({ validateApiKey }))
vi.mock('$lib/server/rateLimit.js', () => ({ rateLimit: vi.fn(async () => ({ success: true })) }))
vi.mock('$lib/server/userActivity.js', () => ({ recordUserActivity }))
vi.mock('$lib/server/auth.js', () => ({
    sessionCookieName: 'session',
    isLocalSignInMethod: () => false,
    validateSessionToken: vi.fn(async () => ({
        session: {
            id: 'session-1',
            userId: sessionUser.id,
            expiresAt: new Date(Date.now() + 60_000),
        },
        user: sessionUser,
    })),
    setSessionTokenCookie: vi.fn(),
    deleteSessionTokenCookie: vi.fn(),
}))

const seenUsers: unknown[] = []
const extensionHandle: Handle = async ({ event, resolve }) => {
    seenUsers.push(event.locals.user)
    if (event.url.pathname === '/ext-test') {
        return new Response(`hello ${event.locals.user?.email}`, { status: 200 })
    }
    return resolve(event)
}
extensions.push({ id: 'test-extension', handle: extensionHandle })

const { handle } = await import('./hooks.server')

function makeEvent(
    path: string,
    opts: { sessionToken?: string | null; headers?: Record<string, string> } = {},
): RequestEvent {
    const url = new URL(`http://localhost${path}`)
    const sessionToken = opts.sessionToken === undefined ? 'session-token' : opts.sessionToken
    return {
        url,
        request: new Request(url, { headers: opts.headers }),
        cookies: { get: () => sessionToken ?? undefined, set: vi.fn(), delete: vi.fn() },
        locals: {},
        getClientAddress: () => '127.0.0.1',
    } as unknown as RequestEvent
}

describe('extension request handles', () => {
    afterEach(() => {
        seenUsers.length = 0
    })

    it('run after auth and can answer a request by themselves', async () => {
        const resolve = vi.fn(async () => new Response('core'))

        const response = await handle({ event: makeEvent('/ext-test'), resolve })

        expect(await response.text()).toBe('hello user@example.com')
        expect(resolve).not.toHaveBeenCalled()
        expect(seenUsers).toEqual([sessionUser])
    })

    it('pass other requests on to core', async () => {
        const resolve = vi.fn(async () => new Response('core'))

        const response = await handle({ event: makeEvent('/'), resolve })

        expect(await response.text()).toBe('core')
        expect(resolve).toHaveBeenCalledTimes(1)
        expect(seenUsers).toEqual([sessionUser])
    })
})

describe('user activity', () => {
    afterEach(() => {
        recordUserActivity.mockClear()
        validateApiKey.mockReset()
        seenUsers.length = 0
    })

    const resolve = async () => new Response('core')

    it('is recorded for a signed-in request', async () => {
        await handle({ event: makeEvent('/'), resolve })

        expect(recordUserActivity).toHaveBeenCalledWith(sessionUser.id)
    })

    it('is recorded for an API key request, for the key owner', async () => {
        validateApiKey.mockResolvedValue({
            user: { ...sessionUser, id: 'key-owner' },
            allowedSources: null,
            scope: 'user',
        })

        await handle({
            event: makeEvent('/api/search', {
                sessionToken: null,
                headers: { authorization: 'Bearer omni_test' },
            }),
            resolve,
        })

        expect(recordUserActivity).toHaveBeenCalledWith('key-owner')
    })

    it('is not recorded for an anonymous request', async () => {
        await handle({ event: makeEvent('/login', { sessionToken: null }), resolve })

        expect(recordUserActivity).not.toHaveBeenCalled()
    })
})
