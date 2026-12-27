import type { LookupAddress } from 'node:dns'
import { createServer, type IncomingHttpHeaders, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { brotliCompressSync, deflateRawSync, deflateSync, gzipSync } from 'node:zlib'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchRemoteImageBytes } from './remoteImage'

const { resolve } = vi.hoisted(() => ({
    resolve: vi.fn<(host: string) => Promise<LookupAddress[]>>(),
}))
vi.mock('node:dns/promises', () => ({ lookup: resolve }))

// The test server listens on loopback, so loopback has to count as public here.
vi.mock('../ipAddress', async (importOriginal) => {
    const { isPublicIp } = await importOriginal<typeof import('../ipAddress')>()
    return { isPublicIp: (ip: string) => ip === '127.0.0.1' || isPublicIp(ip) }
})

const PNG = Buffer.from('not really a png')
const ENCODED: Record<string, [Buffer, string]> = {
    gzip: [gzipSync(PNG), 'gzip'],
    'x-gzip': [gzipSync(PNG), 'x-gzip'],
    'truncated-gzip': [gzipSync(PNG).subarray(0, -8), 'gzip'],
    deflate: [deflateSync(PNG), 'deflate'],
    'raw-deflate': [deflateRawSync(PNG), 'deflate'],
    brotli: [brotliCompressSync(PNG), 'br'],
    bomb: [gzipSync(Buffer.alloc(10_000_001)), 'gzip'],
}

let server: Server
let port: number
let seen: IncomingHttpHeaders[] = []

beforeAll(async () => {
    server = createServer((req, res) => {
        seen.push(req.headers)
        const redirect = (location: string) => res.writeHead(302, { location }).end()
        const image = (body: Buffer, headers = {}) =>
            res.writeHead(200, { 'content-type': 'image/png', ...headers }).end(body)
        if (req.url === '/image') image(PNG)
        else if (req.url?.startsWith('/encoded/')) {
            const [body, encoding] = ENCODED[req.url.slice('/encoded/'.length)]
            image(body, { 'content-encoding': encoding })
        } else if (req.url === '/huge') image(Buffer.alloc(10_000_001))
        else if (req.url === '/redirect') redirect(`http://cdn.test:${port}/image`)
        else if (req.url === '/inward') redirect(`http://internal.test:${port}/image`)
        else res.writeHead(404).end()
    })
    await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
    port = (server.address() as AddressInfo).port
})

afterAll(() => {
    server.close()
})

beforeEach(() => {
    seen = []
    resolve.mockReset()
    resolve.mockImplementation(async (host) => [
        { address: host === 'internal.test' ? '10.0.0.1' : '127.0.0.1', family: 4 },
    ])
})

const get = (path: string) => fetchRemoteImageBytes(`http://images.test:${port}${path}`)

describe('fetchRemoteImageBytes', () => {
    // .test names don't exist, so this only passes if the checked address is the one used.
    it('looks a name up once, connects to that address and keeps the Host header', async () => {
        await expect(get('/image')).resolves.toEqual({ bytes: PNG, contentType: 'image/png' })
        expect(resolve).toHaveBeenCalledTimes(1)
        expect(seen[0].host).toBe(`images.test:${port}`)
    })

    it('does the same on each redirect', async () => {
        await expect(get('/redirect')).resolves.toMatchObject({ bytes: PNG })
        expect(resolve.mock.calls.map(([host]) => host)).toEqual(['images.test', 'cdn.test'])
        expect(seen[1].host).toBe(`cdn.test:${port}`)
    })

    it('refuses a redirect to a private address without connecting', async () => {
        await expect(get('/inward')).rejects.toThrow('not a public address')
        expect(seen).toHaveLength(1)
    })

    it('refuses a name when any of its addresses is private', async () => {
        resolve.mockResolvedValue([
            { address: '127.0.0.1', family: 4 },
            { address: '10.0.0.1', family: 4 },
        ])
        await expect(get('/image')).rejects.toThrow('not a public address')
        expect(seen).toHaveLength(0)
    })

    it('checks address literals as URLs write them', async () => {
        await expect(fetchRemoteImageBytes(`http://[::1]:${port}/image`)).rejects.toThrow(
            'not a public address',
        )
    })

    it.each(['gzip', 'x-gzip', 'truncated-gzip', 'deflate', 'raw-deflate', 'brotli'])(
        'decompresses a %s body',
        async (name) => {
            await expect(get(`/encoded/${name}`)).resolves.toMatchObject({ bytes: PNG })
        },
    )

    it('stops at the size limit', async () => {
        await expect(get('/huge')).rejects.toThrow('too large')
        await expect(get('/encoded/bomb')).rejects.toThrow('too large')
    })
})
