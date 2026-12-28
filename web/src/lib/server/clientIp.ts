import { lookup } from 'node:dns/promises'
import { BlockList, isIP } from 'node:net'

const PRIVATE_SUBNETS = [
    '127.0.0.0/8',
    '10.0.0.0/8',
    '172.16.0.0/12',
    '192.168.0.0/16',
    '169.254.0.0/16',
    '100.64.0.0/10',
    '::1/128',
    'fc00::/7',
    'fe80::/10',
]
// Short enough to follow a proxy container that is recreated with a new address.
const HOSTNAME_TTL_MS = 10_000

export type ClientIpResolver = (peer: string, headers: Headers) => Promise<string>
export type HostLookup = (hostname: string) => Promise<string[]>

const lookupAll: HostLookup = async (hostname) =>
    (await lookup(hostname, { all: true })).map((entry) => entry.address)

/** IPv4 clients on a dual-stack socket show up as ::ffff:a.b.c.d. */
function unmapped(address: string): string {
    return address.trim().replace(/^::ffff:(?=\d+\.)/i, '')
}

function family(address: string): 'ipv4' | 'ipv6' {
    return isIP(address) === 6 ? 'ipv6' : 'ipv4'
}

function addSubnet(list: BlockList, entry: string): void {
    const [address, prefix, ...rest] = entry.split('/')
    const version = isIP(address)
    const maxPrefix = version === 4 ? 32 : 128
    const bits = prefix === undefined ? maxPrefix : Number(prefix)
    if (version === 0 || rest.length > 0 || !/^\d+$/.test(prefix ?? '0') || bits > maxPrefix) {
        throw new Error(`TRUSTED_PROXIES has an invalid address or range: ${entry}`)
    }
    list.addSubnet(address, bits, family(address))
}

/**
 * Works out the client's address behind reverse proxies. The forwarded header is only read when
 * the connection comes from a trusted proxy, so a client that reaches web directly can't choose
 * its own address. With no TRUSTED_PROXIES the connecting address is used as it is.
 */
export function createClientIpResolver(
    env: Record<string, string | undefined>,
    lookupHost: HostLookup = lookupAll,
): ClientIpResolver {
    const entries = (env.TRUSTED_PROXIES ?? '')
        .split(',')
        .map((entry) => entry.trim())
        .filter(Boolean)
    if (entries.length === 0) return async (peer) => peer

    const header = env.CLIENT_IP_HEADER?.trim().toLowerCase() || 'x-forwarded-for'
    const proxyCount = Number(env.TRUSTED_PROXY_COUNT?.trim() || '1')
    if (!Number.isInteger(proxyCount) || proxyCount < 1) {
        throw new Error('TRUSTED_PROXY_COUNT must be a whole number of 1 or more')
    }

    const subnets = new BlockList()
    const hostnames: string[] = []
    for (const entry of entries) {
        if (entry === 'private') {
            PRIVATE_SUBNETS.forEach((subnet) => addSubnet(subnets, subnet))
        } else if (entry.includes('/') || entry.includes(':') || /^[\d.]+$/.test(entry)) {
            addSubnet(subnets, entry)
        } else {
            hostnames.push(entry)
        }
    }

    let resolved: { addresses: Promise<Set<string>>; expiresAt: number } | null = null
    const hostAddresses = (): Promise<Set<string>> => {
        if (!resolved || resolved.expiresAt <= Date.now()) {
            const addresses = Promise.all(
                // A name that doesn't resolve trusts nothing: the proxy may not be running.
                hostnames.map((hostname) => lookupHost(hostname).catch(() => [])),
            ).then((results) => new Set(results.flat().map(unmapped)))
            resolved = { addresses, expiresAt: Date.now() + HOSTNAME_TTL_MS }
        }
        return resolved.addresses
    }

    const isTrusted = async (address: string): Promise<boolean> =>
        subnets.check(address, family(address)) ||
        (hostnames.length > 0 && (await hostAddresses()).has(address))

    return async (peer, headers) => {
        const forwarded = headers.get(header)
        if (!forwarded) return peer

        // Each proxy appends the address it received the request from, so walk from the right,
        // one step per proxy, and only past addresses that are themselves trusted.
        const chain = forwarded.split(',').map(unmapped).reverse()
        let client = unmapped(peer)
        for (const next of chain.slice(0, proxyCount)) {
            if (!isIP(next) || !(await isTrusted(client))) break
            client = next
        }
        return client
    }
}
