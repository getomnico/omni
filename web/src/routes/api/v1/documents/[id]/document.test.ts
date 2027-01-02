import { expect, it, vi } from 'vitest'

vi.mock('$lib/server/db', () => ({ db: {} }))

const { GET } = await import('./+server')

async function searcherRequest(apiKeyScope: 'admin' | 'user') {
    const fetch = vi.fn().mockResolvedValue(Response.json({ results: [] }))
    await GET({
        params: { id: 'doc-1' },
        url: new URL('http://localhost/api/v1/documents/doc-1'),
        fetch,
        locals: {
            user: { id: 'key-user', email: 'admin@example.com' },
            apiKeyScope,
            apiKeyAllowedSources: null,
            logger: { child: () => ({ debug: vi.fn(), error: vi.fn(), info: vi.fn() }) },
        },
    } as unknown as Parameters<typeof GET>[0])
    return JSON.parse(String(fetch.mock.calls[0][1].body))
}

it('tells the searcher whose admin key it is', async () => {
    const body = await searcherRequest('admin')
    expect(body).toMatchObject({ admin_access: true, admin_user_id: 'key-user' })
    expect(body).not.toHaveProperty('user_id')
})

it('reads as the user with a user key', async () => {
    const body = await searcherRequest('user')
    expect(body).toMatchObject({ admin_access: false, user_id: 'key-user' })
    expect(body).not.toHaveProperty('admin_user_id')
})
