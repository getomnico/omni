import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { fetchRemoteImageBytes } from './remoteImage'

describe('fetchRemoteImageBytes', () => {
    let server: Server
    let port: number
    let requests = 0

    beforeAll(async () => {
        server = createServer((_, res) => {
            requests++
            res.writeHead(200, { 'content-type': 'image/png' }).end('png')
        })
        await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
        port = (server.address() as AddressInfo).port
    })
    afterAll(() => server.close())

    it.each(['127.0.0.1', 'localhost', '2130706433', '[::ffff:127.0.0.1]', '[::1]'])(
        'does not connect to %s',
        async (host) => {
            await expect(fetchRemoteImageBytes(`http://${host}:${port}/a.png`)).rejects.toThrow(
                'Pasted image host is not a public address',
            )
            expect(requests).toBe(0)
        },
    )
})
