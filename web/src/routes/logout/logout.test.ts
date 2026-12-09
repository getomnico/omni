import { describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/auth.js', () => ({
    invalidateSession: vi.fn(),
    deleteSessionTokenCookie: vi.fn(),
}))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { POST } = await import('./+server')
const { emitEvent } = await import('$lib/server/extensions/events')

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
})
