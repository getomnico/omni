import { describe, expect, it } from 'vitest'
import { handleCredentialPages, redactedPath } from './redact'

describe('redactedPath', () => {
    it('hides the values of sensitive query parameters, whatever their case', () => {
        const url = new URL(
            'https://omni.example/auth/token?token=eyJ.secret.sig&next=%2Fchat&Code=abc&STATE=xyz',
        )
        const path = redactedPath(url)
        expect(path).toBe('/auth/token?token=REDACTED&next=%2Fchat&Code=REDACTED&STATE=REDACTED')
        expect(path).not.toContain('secret')
    })

    it('hides every copy of a repeated parameter', () => {
        expect(redactedPath(new URL('https://omni.example/x?token=a&token=b'))).toBe(
            '/x?token=REDACTED',
        )
    })

    it('leaves other parameters and bare paths alone', () => {
        expect(redactedPath(new URL('https://omni.example/search?q=roadmap&page=2'))).toBe(
            '/search?q=roadmap&page=2',
        )
        expect(redactedPath(new URL('https://omni.example/chat/abc'))).toBe('/chat/abc')
    })
})

describe('handleCredentialPages', () => {
    const run = async (path: string, response: Response) =>
        handleCredentialPages({
            event: { url: new URL(`https://omni.example${path}`) },
            resolve: async () => response,
        } as unknown as Parameters<typeof handleCredentialPages>[0])

    it('sends no Referer and no caching from the sign-in token page, on success and on error', async () => {
        const redirect = await run(
            '/auth/token',
            new Response(null, { status: 302, headers: { location: '/chat' } }),
        )
        expect(redirect.status).toBe(302)
        expect(redirect.headers.get('location')).toBe('/chat')
        expect(redirect.headers.get('referrer-policy')).toBe('no-referrer')
        expect(redirect.headers.get('cache-control')).toBe('no-store')

        const failed = await run('/auth/token', new Response('expired', { status: 400 }))
        expect(failed.status).toBe(400)
        expect(await failed.text()).toBe('expired')
        expect(failed.headers.get('referrer-policy')).toBe('no-referrer')
    })

    it('leaves other pages alone', async () => {
        const original = new Response('ok')
        expect(await run('/chat', original)).toBe(original)
    })
})
