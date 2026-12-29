import { describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/auth.js', () => ({
    invalidateSession: vi.fn(),
    deleteSessionTokenCookie: vi.fn(),
}))
vi.mock('$lib/server/desktop', () => ({ revokeDesktopDevice: vi.fn() }))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { POST } = await import('./+server')
const { emitEvent } = await import('$lib/server/extensions/events')
const { revokeDesktopDevice } = await import('$lib/server/desktop')

function logoutEvent(session: { id: string; deviceId: string | null }) {
    return {
        request: new Request('http://localhost/logout', { method: 'POST' }),
        cookies: {},
        locals: { user: { id: 'user-1', email: 'user@example.com' }, session, requestId: 'req-1' },
        getClientAddress: () => '10.0.0.1',
    } as unknown as Parameters<typeof POST>[0]
}

describe('POST /logout', () => {
    it('emits auth.logout with the signed-out user as actor', async () => {
        const event = {
            request: new Request('http://localhost/logout', {
                method: 'POST',
                headers: { 'user-agent': 'test-agent' },
            }),
            cookies: {},
            locals: {
                user: { id: 'user-1', email: 'user@example.com' },
                session: { id: 'session-1' },
                requestId: 'req-1',
            },
            getClientAddress: () => '10.0.0.1',
        } as unknown as Parameters<typeof POST>[0]

        await expect(POST(event)).rejects.toMatchObject({ status: 302 })

        expect(emitEvent).toHaveBeenCalledWith('auth.logout', {
            actor: { type: 'user', id: 'user-1', email: 'user@example.com' },
            occurredAt: expect.any(Date),
            ip: '10.0.0.1',
            userAgent: 'test-agent',
            requestId: 'req-1',
            userId: 'user-1',
        })
    })

    // Otherwise the app would open a new session with its device token straight away.
    it("signs out the desktop device behind a desktop app's session", async () => {
        await expect(POST(logoutEvent({ id: 's-2', deviceId: 'device-1' }))).rejects.toMatchObject({
            status: 302,
        })
        expect(revokeDesktopDevice).toHaveBeenCalledWith('device-1', 'user-1')
    })

    it('leaves devices alone for a browser session', async () => {
        vi.mocked(revokeDesktopDevice).mockClear()
        await expect(POST(logoutEvent({ id: 's-3', deviceId: null }))).rejects.toMatchObject({
            status: 302,
        })
        expect(revokeDesktopDevice).not.toHaveBeenCalled()
    })
})
