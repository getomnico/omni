import { BlockList, isIP } from 'node:net'

// The same ranges as `is_public_ip` in shared/src/net.rs.
const PRIVATE_IPV4 = new BlockList()
for (const [network, prefix] of [
    ['0.0.0.0', 8],
    ['10.0.0.0', 8],
    ['100.64.0.0', 10],
    ['127.0.0.0', 8],
    ['168.63.129.16', 32],
    ['169.254.0.0', 16],
    ['172.16.0.0', 12],
    ['192.0.0.0', 24],
    ['192.0.2.0', 24],
    ['192.88.99.0', 24],
    ['192.168.0.0', 16],
    ['198.18.0.0', 15],
    ['198.51.100.0', 24],
    ['203.0.113.0', 24],
    ['224.0.0.0', 3],
] as const) {
    PRIVATE_IPV4.addSubnet(network, prefix, 'ipv4')
}
const INTERNET_IPV6 = new BlockList()
INTERNET_IPV6.addSubnet('2000::', 3, 'ipv6')
const RESERVED_IPV6 = new BlockList()
for (const [network, prefix] of [
    ['2001::', 23],
    ['2001:db8::', 32],
    ['2002::', 16],
    ['3fff::', 20],
] as const) {
    RESERVED_IPV6.addSubnet(network, prefix, 'ipv6')
}

export function isPublicIp(ip: string): boolean {
    if (isIP(ip) === 4) return !PRIVATE_IPV4.check(ip, 'ipv4')
    if (isIP(ip) === 6) {
        const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/i.exec(ip)
        if (mapped) return isPublicIp(mapped[1])
        // NAT64 addresses carry an IPv4 address in the last 32 bits.
        const nat64 = /^64:ff9b::(?:([0-9a-f]{1,4}):)?([0-9a-f]{1,4})$/i.exec(ip)
        if (nat64) {
            const [high, low] = [nat64[1] ?? '0', nat64[2]].map((part) => parseInt(part, 16))
            return isPublicIp([high >> 8, high & 255, low >> 8, low & 255].join('.'))
        }
        return INTERNET_IPV6.check(ip, 'ipv6') && !RESERVED_IPV6.check(ip, 'ipv6')
    }
    return false
}

const RFC1918 = new BlockList()
for (const [network, prefix] of [
    ['10.0.0.0', 8],
    ['172.16.0.0', 12],
    ['192.168.0.0', 16],
] as const) {
    RFC1918.addSubnet(network, prefix, 'ipv4')
}

/** Private IPv4 as written; IPv6 forms of these ranges don't count. */
export function isRfc1918(ip: string): boolean {
    return isIP(ip) === 4 && RFC1918.check(ip, 'ipv4')
}
