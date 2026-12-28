import { afterEach, describe, expect, it, vi } from 'vitest'

const db = { transaction: vi.fn(), insert: vi.fn(), query: {} }
const getSourceById = vi.fn()

vi.mock('$lib/server/db', () => ({ db }))
vi.mock('$lib/server/db/sources', () => ({ getSourceById, getSourcesByType: vi.fn() }))

const createSource = (await import('./+server')).POST
const credentials = await import('../service-credentials/+server')

/** A signed-in member, who owns the source that `getSourceById` returns. */
function memberEvent(method: 'POST' | 'PATCH', body: unknown) {
    const request = new Request('http://localhost/api', { method, body: JSON.stringify(body) })
    return { request, fetch: vi.fn(), locals: { user: { id: 'member-1', role: 'user' } } } as never
}

async function statusOf(call: unknown): Promise<number | undefined> {
    try {
        return ((await call) as Response).status
    } catch (err) {
        return (err as { status?: number }).status
    }
}

describe('adding a source by API', () => {
    afterEach(() => vi.clearAllMocks())

    it.each([
        ['web', { root_url: 'http://internal.test' }],
        ['nextcloud', { server_url: 'http://internal.test' }],
        ['github', { api_url: 'http://internal.test' }],
        ['local_files', { base_path: '/' }],
    ])('refuses a personal %s source from a member', async (sourceType, config) => {
        const event = memberEvent('POST', { name: 'x', sourceType, config, scope: 'user' })
        expect(await statusOf(createSource(event))).toBe(403)
        expect(db.transaction).not.toHaveBeenCalled()
    })

    it.each(['POST', 'PATCH'] as const)(
        'refuses a login sent with %s by the member who owns the source',
        async (method) => {
            getSourceById.mockResolvedValue({ id: 's1', createdBy: 'member-1', scope: 'user' })
            const event = memberEvent(method, {
                sourceId: 's1',
                provider: 'nextcloud',
                authType: 'basic_auth',
                credentials: { password: 'x' },
            })
            expect(await statusOf(credentials[method](event))).toBe(403)
            expect(getSourceById).not.toHaveBeenCalled()
        },
    )
})
