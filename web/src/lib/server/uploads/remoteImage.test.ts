import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { fetchRemoteImageBytes, isPublicIp } from './remoteImage'

describe('isPublicIp', () => {
    it('accepts public addresses', () => {
        expect(isPublicIp('93.184.216.34')).toBe(true)
        expect(isPublicIp('2606:2800:220:1:248:1893:25c8:1946')).toBe(true)
    })

    it.each([
        ['10.0.0.1'],
        ['127.0.0.1'],
        ['0.0.0.0'],
        ['169.254.1.1'],
        ['172.16.0.1'],
        ['172.31.255.255'],
        ['192.168.1.30'],
        ['100.64.0.1'],
        ['100.127.255.255'],
        ['::1'],
        ['::'],
        ['fe80::1'],
        ['fd00::1'],
        ['::ffff:192.168.1.30'],
        ['::ffff:127.0.0.1'],
        ['168.63.129.16'],
        ['192.0.0.8'],
        ['198.18.0.1'],
        ['224.0.0.1'],
        ['255.255.255.255'],
        ['fe90::1'],
        ['fec0::1'],
        ['64:ff9b::a00:1'],
        ['2002:a00:1::1'],
        ['::7f00:1'],
    ])('rejects private/reserved %s', (ip) => {
        expect(isPublicIp(ip)).toBe(false)
    })

    it('rejects garbage', () => {
        expect(isPublicIp('not-an-ip')).toBe(false)
    })
})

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
