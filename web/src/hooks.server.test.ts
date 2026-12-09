import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Handle, RequestEvent } from '@sveltejs/kit'
import type { OmniServerExtension } from '$lib/server/extensions/types'

const { extensions, sessionUser } = vi.hoisted(() => ({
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
vi.mock('$lib/server/telemetry.js', () => ({
    initTelemetry: vi.fn(),
    extractTraceContext: vi.fn(),
    getRequestId: () => 'req-1',
}))
vi.mock('$lib/server/apiKeys.js', () => ({ validateApiKey: vi.fn() }))
vi.mock('$lib/server/rateLimit.js', () => ({ rateLimit: vi.fn() }))
vi.mock('$lib/server/auth.js', () => ({
    sessionCookieName: 'session',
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

function makeEvent(path: string): RequestEvent {
    const url = new URL(`http://localhost${path}`)
    return {
        url,
        request: new Request(url),
        cookies: { get: () => 'session-token', set: vi.fn(), delete: vi.fn() },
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
