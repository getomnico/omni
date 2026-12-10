import { describe, expect, it, vi } from 'vitest'

vi.mock('$env/dynamic/private', () => ({ env: { AI_SERVICE_URL: 'http://ai.test' } }))

const list = await import('./+server')
const remove = await import('./[id]/+server')

type User = { id: string; role: 'admin' | 'member' } | null

function event(user: User, request = new Request('http://localhost/api/usage/prices')) {
    return { locals: { user }, request, params: { id: 'price-1' } } as never
}

describe('/api/usage/prices', () => {
    it.each([
        ['anonymous', null],
        ['member', { id: 'u1', role: 'member' as const }],
    ])('returns 403 to a %s on every method', async (_name, user) => {
        const fetchSpy = vi.fn()
        vi.stubGlobal('fetch', fetchSpy)

        const responses = await Promise.all([
            list.GET(event(user)),
            list.POST(event(user, new Request('http://localhost', { method: 'POST', body: '{}' }))),
            remove.DELETE(event(user)),
        ])

        expect(responses.map((r) => r.status)).toEqual([403, 403, 403])
        expect(fetchSpy).not.toHaveBeenCalled()
        vi.unstubAllGlobals()
    })

    it('forwards an admin GET to omni-ai', async () => {
        const fetchSpy = vi.fn().mockResolvedValue(Response.json({ prices: [] }))
        vi.stubGlobal('fetch', fetchSpy)

        const response = await list.GET(event({ id: 'a1', role: 'admin' }))

        expect(response.status).toBe(200)
        expect(fetchSpy).toHaveBeenCalledWith('http://ai.test/usage/prices')
        vi.unstubAllGlobals()
    })
})
