import { BlockList, isIP } from 'node:net'

function blockList(ranges: [string, number][]): BlockList {
    const list = new BlockList()
    for (const [network, prefix] of ranges) {
        list.addSubnet(network, prefix, isIP(network) === 4 ? 'ipv4' : 'ipv6')
    }
    return list
}

const RFC1918 = blockList([
    ['10.0.0.0', 8],
    ['172.16.0.0', 12],
    ['192.168.0.0', 16],
])

const NOT_PUBLIC = blockList([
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
    ['224.0.0.0', 4],
    ['240.0.0.0', 4],
    ['64:ff9b:1::', 48],
    ['2001::', 32],
    ['2001:db8::', 32],
    ['2002::', 16],
    ['fc00::', 7],
    ['fe80::', 10],
    ['fec0::', 10],
    ['ff00::', 8],
])

/** The eight 16-bit groups of a valid IPv6 address. */
function groups(address: string): number[] {
    let text = address
    const dotted = /(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(text)
    if (dotted) {
        const [a, b, c, d] = dotted.slice(1).map(Number)
        const tail = `${((a << 8) | b).toString(16)}:${((c << 8) | d).toString(16)}`
        text = text.slice(0, dotted.index) + tail
    }
    const [head, tail] = text.split('::')
    const parse = (part: string | undefined) =>
        part ? part.split(':').map((g) => parseInt(g, 16)) : []
    const start = parse(head)
    const end = parse(tail)
    return [...start, ...Array<number>(8 - start.length - end.length).fill(0), ...end]
}

/** The IPv4 address an IPv6 address stands for (mapped, translated, compatible, NAT64). */
function embeddedIPv4(address: string): string | null {
    const g = groups(address)
    const dotted = (high: number, low: number) =>
        `${high >> 8}.${high & 255}.${low >> 8}.${low & 255}`
    const zeros = (from: number, to: number) => g.slice(from, to).every((x) => x === 0)
    if (zeros(0, 5) && g[5] === 0xffff) return dotted(g[6], g[7])
    if (zeros(0, 4) && g[4] === 0xffff && g[5] === 0) return dotted(g[6], g[7])
    // ::/96, but not :: and ::1.
    if (zeros(0, 6) && (g[6] !== 0 || g[7] > 1)) return dotted(g[6], g[7])
    if (g[0] === 0x64 && g[1] === 0xff9b && zeros(2, 6)) return dotted(g[6], g[7])
    return null
}

/** Private IPv4 as written; IPv6 forms of these ranges don't count. */
export function isRfc1918(address: string): boolean {
    return isIP(address) === 4 && RFC1918.check(address, 'ipv4')
}

export function isPublicIp(address: string): boolean {
    const family = isIP(address)
    // A zone such as fe80::1%eth0 only ever goes with a link-local address.
    if (family === 0 || address.includes('%')) return false
    if (family === 6) {
        const inner = embeddedIPv4(address)
        if (inner) return isPublicIp(inner)
        // Reserved, including :: and ::1. Not a BlockList range: that would match IPv4 too.
        if (groups(address)[0] < 0x1000) return false
    }
    return !NOT_PUBLIC.check(address, family === 4 ? 'ipv4' : 'ipv6')
}
