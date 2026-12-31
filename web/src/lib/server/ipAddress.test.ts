import { describe, expect, it } from 'vitest'
import { isPublicIp, isRfc1918 } from './ipAddress'

describe('isPublicIp', () => {
    it('accepts public addresses', () => {
        expect(isPublicIp('93.184.216.34')).toBe(true)
        expect(isPublicIp('2606:2800:220:1:248:1893:25c8:1946')).toBe(true)
        expect(isPublicIp('172.32.0.1')).toBe(true)
        expect(isPublicIp('100.128.0.1')).toBe(true)
        expect(isPublicIp('::ffff:8.8.8.8')).toBe(true)
        expect(isPublicIp('64:ff9b::808:808')).toBe(true)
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
        ['fd::1'],
        ['ff::1'],
        ['::ffff:7f00:1'],
        ['2001:db8::1'],
        ['203.0.113.1'],
    ])('rejects private/reserved %s', (ip) => {
        expect(isPublicIp(ip)).toBe(false)
    })

    it('rejects garbage', () => {
        expect(isPublicIp('not-an-ip')).toBe(false)
    })
})

describe('isRfc1918', () => {
    it.each(['10.0.0.1', '172.16.0.1', '172.31.255.255', '192.168.1.30'])('includes %s', (ip) => {
        expect(isRfc1918(ip)).toBe(true)
    })

    it.each(['127.0.0.1', '169.254.169.254', '100.64.0.1', '172.32.0.1', '::ffff:10.0.0.1'])(
        'excludes %s',
        (ip) => {
            expect(isRfc1918(ip)).toBe(false)
        },
    )
})
