import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { env } = vi.hoisted(() => ({ env: {} as Record<string, string | undefined> }))
vi.unmock('$lib/server/service-secret')
vi.mock('$env/dynamic/private', () => ({ env }))

const SECRET = 'web-secret-0123456789abcdef0123456789'

describe('serviceFetch', () => {
    const fetchMock = vi.fn(async () => new Response('{}'))

    beforeEach(() => {
        vi.resetModules()
        vi.stubGlobal('fetch', fetchMock)
        fetchMock.mockClear()
        delete env.WEB_SERVICE_SECRET
        delete env.SERVICE_SECRETS_DIR
    })
    afterEach(() => vi.unstubAllGlobals())

    async function sentHeaders(): Promise<Headers> {
        const { serviceFetch } = await import('./service-secret')
        await serviceFetch('http://ai/models', { headers: { 'X-Other': 'kept' } })
        const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
        expect(init.redirect).toBe('error')
        return init.headers as Headers
    }

    it('sends the secret from the environment with the other headers', async () => {
        env.WEB_SERVICE_SECRET = SECRET
        const headers = await sentHeaders()
        expect(headers.get('omni-caller-secret')).toBe(SECRET)
        expect(headers.get('x-other')).toBe('kept')
    })

    it('reads the secret from the secrets directory', async () => {
        const dir = mkdtempSync(join(tmpdir(), 'omni-secrets-'))
        writeFileSync(join(dir, 'WEB_SERVICE_SECRET'), `${SECRET}\n`)
        env.SERVICE_SECRETS_DIR = dir
        expect((await sentHeaders()).get('omni-caller-secret')).toBe(SECRET)
    })

    it('fails without a secret or with a short one', async () => {
        await expect(sentHeaders()).rejects.toThrow('must be set')
        env.WEB_SERVICE_SECRET = 'short'
        await expect(sentHeaders()).rejects.toThrow('at least 32')
        expect(fetchMock).not.toHaveBeenCalled()
    })
})
