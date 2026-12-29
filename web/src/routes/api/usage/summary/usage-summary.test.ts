import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/config', () => ({
    getConfig: () => ({ services: { aiServiceUrl: 'http://ai' } }),
}))

const { GET } = await import('./+server')

const emptyTotals = {
    request_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    cache_read_tokens: 0,
    cache_creation_tokens: 0,
    cache_hit_rate: null,
}

const summary = {
    time_zone: 'UTC',
    start: '2026-11-11',
    end: '2026-12-10',
    totals: emptyTotals,
    by_model: [],
    daily: [],
}

type Role = 'admin' | 'user'

const fetchMock = vi.fn()

beforeEach(() => {
    fetchMock.mockReset()
    fetchMock.mockResolvedValue(new Response(JSON.stringify(summary), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
})

function event(query: string, role: Role | null) {
    return {
        url: new URL(`http://localhost/api/usage/summary${query}`),
        locals: {
            user: role ? { id: `${role}-1`, email: `${role}@example.com`, role } : null,
            logger: { error: vi.fn() },
        },
    } as unknown as Parameters<typeof GET>[0]
}

function aiServiceQuery(): URLSearchParams {
    const [url] = fetchMock.mock.calls[0]
    return new URL(String(url)).searchParams
}

describe('GET /api/usage/summary', () => {
    it('rejects anonymous requests', async () => {
        const ctx = event('', null)
        expect((await GET(ctx)).status).toBe(401)
        expect(fetchMock).not.toHaveBeenCalled()
    })

    it("asks only for the signed-in user's usage", async () => {
        const ctx = event('?start=2026-11-01&end=2026-11-30', 'user')
        const response = await GET(ctx)

        expect(response.status).toBe(200)
        const query = aiServiceQuery()
        expect(query.get('user_id')).toBe('user-1')
        expect(query.get('start')).toBe('2026-11-01')
        expect(query.get('end')).toBe('2026-11-30')
    })

    it("does not give anyone another user's usage", async () => {
        for (const role of ['user', 'admin'] as const) {
            for (const query of ['?user_id=someone-else', '?days=7&user_id=someone-else']) {
                const ctx = event(query, role)
                expect((await GET(ctx)).status).toBe(403)
                expect(fetchMock).not.toHaveBeenCalled()
            }
        }
    })

    it('gives an admin only their own usage', async () => {
        const ctx = event('', 'admin')
        expect((await GET(ctx)).status).toBe(200)
        expect(aiServiceQuery().get('user_id')).toBe('admin-1')
    })

    it('rejects malformed dates and day counts', async () => {
        for (const query of ['?start=yesterday', '?end=2026-1-1', '?days=-3', '?days=all']) {
            const ctx = event(query, 'user')
            expect((await GET(ctx)).status).toBe(400)
            expect(fetchMock).not.toHaveBeenCalled()
        }
    })

    it('passes a day count through', async () => {
        const ctx = event('?days=7', 'user')
        expect((await GET(ctx)).status).toBe(200)
        expect(aiServiceQuery().get('days')).toBe('7')
    })

    it('fails when the AI service answers with something unexpected', async () => {
        const ctx = event('', 'user')
        fetchMock.mockResolvedValue(new Response(JSON.stringify({ usage: [] }), { status: 200 }))
        expect((await GET(ctx)).status).toBe(502)
    })
})
