import { describe, expect, it, vi } from 'vitest'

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
    by_purpose: [],
    daily: [],
}

type Role = 'admin' | 'user'

function event(query: string, role: Role | null) {
    return {
        url: new URL(`http://localhost/api/usage/summary${query}`),
        fetch: vi.fn().mockResolvedValue(new Response(JSON.stringify(summary), { status: 200 })),
        locals: {
            user: role ? { id: `${role}-1`, email: `${role}@example.com`, role } : null,
            logger: { error: vi.fn() },
        },
    } as unknown as Parameters<typeof GET>[0]
}

function aiServiceQuery(ctx: Parameters<typeof GET>[0]): URLSearchParams {
    const [url] = vi.mocked(ctx.fetch).mock.calls[0]
    return new URL(String(url)).searchParams
}

describe('GET /api/usage/summary', () => {
    it('rejects anonymous requests', async () => {
        const ctx = event('', null)
        expect((await GET(ctx)).status).toBe(401)
        expect(ctx.fetch).not.toHaveBeenCalled()
    })

    it('scopes a regular user to their own usage', async () => {
        const ctx = event('?start=2026-11-01&end=2026-11-30', 'user')
        const response = await GET(ctx)

        expect(response.status).toBe(200)
        const query = aiServiceQuery(ctx)
        expect(query.get('user_id')).toBe('user-1')
        expect(query.get('start')).toBe('2026-11-01')
        expect(query.get('end')).toBe('2026-11-30')
    })

    it('does not give a regular user the org total', async () => {
        const ctx = event('?scope=org', 'user')
        expect((await GET(ctx)).status).toBe(403)
        expect(ctx.fetch).not.toHaveBeenCalled()
    })

    it("does not give anyone another user's usage", async () => {
        for (const role of ['user', 'admin'] as const) {
            for (const query of ['?user_id=someone-else', '?scope=org&user_id=someone-else']) {
                const ctx = event(query, role)
                expect((await GET(ctx)).status).toBe(403)
                expect(ctx.fetch).not.toHaveBeenCalled()
            }
        }
    })

    it('gives an admin their own usage by default', async () => {
        const ctx = event('', 'admin')
        expect((await GET(ctx)).status).toBe(200)
        expect(aiServiceQuery(ctx).get('user_id')).toBe('admin-1')
    })

    it('gives an admin the org total', async () => {
        const ctx = event('?scope=org', 'admin')
        expect((await GET(ctx)).status).toBe(200)
        expect(aiServiceQuery(ctx).has('user_id')).toBe(false)
    })

    it('rejects malformed dates and day counts', async () => {
        for (const query of ['?start=yesterday', '?end=2026-1-1', '?days=-3', '?days=all']) {
            const ctx = event(query, 'user')
            expect((await GET(ctx)).status).toBe(400)
            expect(ctx.fetch).not.toHaveBeenCalled()
        }
    })

    it('passes a day count through', async () => {
        const ctx = event('?days=7', 'user')
        expect((await GET(ctx)).status).toBe(200)
        expect(aiServiceQuery(ctx).get('days')).toBe('7')
    })

    it('fails when the AI service answers with something unexpected', async () => {
        const ctx = event('', 'user')
        vi.mocked(ctx.fetch).mockResolvedValue(
            new Response(JSON.stringify({ usage: [] }), { status: 200 }),
        )
        expect((await GET(ctx)).status).toBe(502)
    })
})
