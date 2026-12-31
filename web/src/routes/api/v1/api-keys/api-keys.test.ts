import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/apiKeys', () => ({
    createApiKey: vi.fn(async () => ({ id: 'key-1', key: 'omni_secret', prefix: 'omni_secret' })),
    listApiKeys: vi.fn(),
    revokeApiKey: vi.fn(async () => true),
    deleteApiKey: vi.fn(async () => true),
}))
vi.mock('$lib/server/limits.js', () => ({ enforceLimit: vi.fn(async () => null), LIMITS: {} }))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { POST, PATCH, DELETE } = await import('./+server')
const { emitEvent } = await import('$lib/server/extensions/events')

const KEY_ID = '01KC0000000000000000000000'

function makeEvent(method: string, body: unknown) {
    return {
        request: new Request('http://localhost/api/v1/api-keys', {
            method,
            body: JSON.stringify(body),
            headers: { 'content-type': 'application/json', 'user-agent': 'test-agent' },
        }),
        locals: {
            user: { id: 'user-1', email: 'user@example.com', role: 'user' },
            requestId: 'req-1',
        },
        getClientAddress: () => '10.0.0.1',
    } as unknown as Parameters<typeof POST>[0]
}

const context = {
    actor: { type: 'user', id: 'user-1', email: 'user@example.com' },
    occurredAt: expect.any(Date),
    ip: '10.0.0.1',
    userAgent: 'test-agent',
    requestId: 'req-1',
}

describe('API key events', () => {
    afterEach(() => vi.clearAllMocks())

    it('emits apiKey.created without the key itself', async () => {
        const response = await POST(makeEvent('POST', { name: 'ci', scope: 'user' }))

        expect(response.status).toBe(201)
        expect(emitEvent).toHaveBeenCalledWith('apiKey.created', {
            ...context,
            keyId: 'key-1',
            userId: 'user-1',
            name: 'ci',
            scope: 'user',
            allowedSources: null,
            expiresAt: null,
        })
        expect(JSON.stringify(vi.mocked(emitEvent).mock.calls)).not.toContain('omni_secret')
    })

    it('emits apiKey.revoked when a key is revoked', async () => {
        const response = await PATCH(makeEvent('PATCH', { id: KEY_ID, action: 'revoke' }))

        expect(response.status).toBe(200)
        expect(emitEvent).toHaveBeenCalledWith('apiKey.revoked', {
            ...context,
            keyId: KEY_ID,
            userId: 'user-1',
            deleted: false,
        })
    })

    it('emits apiKey.revoked when a key is deleted', async () => {
        const response = await DELETE(makeEvent('DELETE', { id: KEY_ID }))

        expect(response.status).toBe(200)
        expect(emitEvent).toHaveBeenCalledWith('apiKey.revoked', {
            ...context,
            keyId: KEY_ID,
            userId: 'user-1',
            deleted: true,
        })
    })
})

describe('creating a key with an API key', () => {
    afterEach(() => vi.clearAllMocks())

    it.each([
        ['public', null, { scope: 'user' }, 403],
        ['user', ['web'], { scope: 'user' }, 403],
        ['user', ['web'], { scope: 'user', allowed_sources: ['web', 'gmail'] }, 403],
        ['user', ['web'], { scope: 'user', allowed_sources: [] }, 400],
        ['user', ['web'], { scope: 'public', allowed_sources: ['web'] }, 201],
        ['user', null, { scope: 'user' }, 201],
    ])('%s key limited to %j asking for %j gets %i', async (scope, allowed, body, status) => {
        const event = makeEvent('POST', { name: 'ci', ...body })
        event.locals.apiKeyScope = scope as 'public' | 'user'
        event.locals.apiKeyAllowedSources = allowed

        expect((await POST(event)).status).toBe(status)
    })
})
