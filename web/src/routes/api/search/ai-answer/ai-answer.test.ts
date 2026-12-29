import { afterEach, describe, expect, it, vi } from 'vitest'

const { POST } = await import('./+server')

describe('POST /api/search/ai-answer', () => {
    afterEach(() => vi.restoreAllMocks())

    it('rejects anonymous requests before parsing JSON or calling searcher', async () => {
        const request = new Request('http://localhost/api/search/ai-answer', {
            method: 'POST',
            body: '{invalid',
        })
        const bodySpy = vi.spyOn(request, 'json')
        const fetch = vi.fn()
        let status: number | undefined

        try {
            await POST({
                request,
                fetch,
                locals: { user: null },
            } as unknown as Parameters<typeof POST>[0])
        } catch (err) {
            status = (err as { status?: number }).status
        }

        expect(status).toBe(401)
        expect(bodySpy).not.toHaveBeenCalled()
        expect(fetch).not.toHaveBeenCalled()
    })

    it('passes the selected sources to the summary search and keeps the response private', async () => {
        const request = new Request('http://localhost/api/search/ai-answer', {
            method: 'POST',
            body: JSON.stringify({ query: 'report', source_types: ['slack'] }),
        })
        const fetch = vi.fn().mockResolvedValue(new Response('answer'))
        const response = await POST({
            request,
            fetch,
            locals: { user: { id: 'user-1', email: 'user@example.com', configuration: {} } },
        } as unknown as Parameters<typeof POST>[0])

        expect(fetch).toHaveBeenCalledOnce()
        expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({
            source_types: ['slack'],
            user_id: 'user-1',
            user_email: 'user@example.com',
        })
        expect(response.headers.get('cache-control')).toBe('private, no-store')
        expect(await response.text()).toBe('answer')
    })
})
