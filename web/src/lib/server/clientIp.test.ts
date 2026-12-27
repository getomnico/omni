import { describe, expect, it, vi } from 'vitest'
import { createClientIpResolver } from './clientIp'

const forwarded = (value: string, name = 'x-forwarded-for') => new Headers({ [name]: value })

describe('client address', () => {
    it('is the connecting address when no proxy is trusted', async () => {
        for (const env of [{}, { TRUSTED_PROXIES: '' }]) {
            const resolve = createClientIpResolver(env)
            expect(await resolve('10.0.0.2', forwarded('6.6.6.6'))).toBe('10.0.0.2')
        }
    })

    it('comes from the header on a connection from a trusted proxy', async () => {
        const resolve = createClientIpResolver({ TRUSTED_PROXIES: '172.18.0.0/16' })
        expect(await resolve('172.18.0.5', forwarded('203.0.113.7'))).toBe('203.0.113.7')
        expect(await resolve('::ffff:172.18.0.5', forwarded('203.0.113.8'))).toBe('203.0.113.8')
    })

    it('ignores the header from anyone else', async () => {
        const resolve = createClientIpResolver({ TRUSTED_PROXIES: '172.18.0.5' })
        expect(await resolve('198.51.100.1', forwarded('6.6.6.6'))).toBe('198.51.100.1')
    })

    it('is the connecting address when the header is missing or not an address', async () => {
        const resolve = createClientIpResolver({ TRUSTED_PROXIES: 'private' })
        expect(await resolve('10.0.0.2', new Headers())).toBe('10.0.0.2')
        expect(await resolve('10.0.0.2', forwarded('unknown'))).toBe('10.0.0.2')
    })

    it('ignores entries a client put in front of the proxy entry, even for private clients', async () => {
        const resolve = createClientIpResolver({ TRUSTED_PROXIES: 'private' })
        expect(await resolve('10.244.0.3', forwarded('6.6.6.6, 10.1.2.3'))).toBe('10.1.2.3')
    })

    it('goes past a second proxy only when that proxy is trusted', async () => {
        const resolve = createClientIpResolver({
            TRUSTED_PROXIES: '169.254.0.0/16,34.1.2.3',
            TRUSTED_PROXY_COUNT: '2',
        })
        const viaBalancer = forwarded('6.6.6.6, 203.0.113.7, 34.1.2.3')
        expect(await resolve('169.254.1.1', viaBalancer)).toBe('203.0.113.7')
        const direct = forwarded('6.6.6.6, 203.0.113.9')
        expect(await resolve('169.254.1.1', direct)).toBe('203.0.113.9')
    })

    it('reads the configured header', async () => {
        const resolve = createClientIpResolver({
            TRUSTED_PROXIES: 'private',
            CLIENT_IP_HEADER: 'X-Real-IP',
        })
        expect(await resolve('10.0.0.2', forwarded('203.0.113.7', 'x-real-ip'))).toBe('203.0.113.7')
        expect(await resolve('10.0.0.2', forwarded('6.6.6.6'))).toBe('10.0.0.2')
    })

    it('trusts a proxy by hostname, and nothing when the name does not resolve', async () => {
        const lookup = vi.fn(async (name: string) => {
            if (name !== 'caddy') throw new Error('ENOTFOUND')
            return ['172.18.0.5']
        })
        const resolve = createClientIpResolver({ TRUSTED_PROXIES: 'caddy,gone' }, lookup)
        expect(await resolve('172.18.0.5', forwarded('203.0.113.7'))).toBe('203.0.113.7')
        expect(await resolve('172.18.0.1', forwarded('6.6.6.6'))).toBe('172.18.0.1')
        expect(lookup).toHaveBeenCalledTimes(2)
    })

    it('rejects a bad setting at startup', () => {
        for (const TRUSTED_PROXIES of ['10.0.0.0/33', '10.0.0', '10.0.0.0/', 'fd00::/x']) {
            expect(() => createClientIpResolver({ TRUSTED_PROXIES })).toThrow('TRUSTED_PROXIES')
        }
        expect(() =>
            createClientIpResolver({ TRUSTED_PROXIES: 'private', TRUSTED_PROXY_COUNT: '0' }),
        ).toThrow('TRUSTED_PROXY_COUNT')
    })
})
