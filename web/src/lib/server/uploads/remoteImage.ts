// Server-side fetch for images pasted as remote URLs (Safari web-image
// pastes expose only text/html, never files). The URL comes from user
// content, so this is a classic SSRF foothold: validate scheme, connect only
// to public addresses, follow redirects manually re-validating each hop, cap
// size, and require an image type.

import { lookup, type LookupAddress } from 'node:dns'
import { request as httpRequest, type IncomingMessage } from 'node:http'
import { request as httpsRequest } from 'node:https'
import { isIP, type LookupFunction } from 'node:net'
import { isPublicIp } from '../ipAddress'

const ALLOWED_REDIRECTS = 3
const FETCH_TIMEOUT_MS = 15_000
const MAX_IMAGE_BYTES = 10_000_000

export class UrlFetchError extends Error {
    constructor(
        message: string,
        readonly status: number = 400,
    ) {
        super(message)
    }
}

// Node connects to the addresses this returns, so the ones checked are the ones used.
const lookupPublic: LookupFunction = (hostname, options, callback) => {
    lookup(hostname, { ...options, all: true }, (err, addresses: LookupAddress[]) => {
        if (err || addresses.length === 0) {
            callback(new UrlFetchError('Pasted image host could not be resolved'), '')
        } else if (addresses.some((a) => !isPublicIp(a.address))) {
            callback(new UrlFetchError('Pasted image host is not a public address'), '')
        } else if (options.all) {
            callback(null, addresses)
        } else {
            callback(null, addresses[0].address, addresses[0].family)
        }
    })
}

function get(url: URL): Promise<IncomingMessage> {
    // Node skips the lookup when the host is already an IP address.
    const host = url.hostname.replace(/^\[|\]$/g, '')
    if (isIP(host) && !isPublicIp(host)) {
        throw new UrlFetchError('Pasted image host is not a public address')
    }
    const request = url.protocol === 'https:' ? httpsRequest : httpRequest
    return new Promise((resolve, reject) => {
        request(url, {
            lookup: lookupPublic,
            signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
            headers: {
                accept: 'image/*',
                'accept-encoding': 'identity',
                // Some image hosts refuse requests without one.
                'user-agent': 'node',
            },
        })
            .on('response', resolve)
            .on('error', reject)
            .end()
    })
}

function assertHttpUrl(value: string): URL {
    let url: URL
    try {
        url = new URL(value)
    } catch {
        throw new UrlFetchError('Pasted image URL is malformed')
    }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
        throw new UrlFetchError('Pasted image URL must be http(s)')
    }
    return url
}

async function openImageResponse(rawUrl: string): Promise<IncomingMessage> {
    let url = assertHttpUrl(rawUrl)
    for (let hop = 0; hop <= ALLOWED_REDIRECTS; hop++) {
        const resp = await get(url)
        const status = resp.statusCode ?? 0
        if (status >= 300 && status < 400) {
            const location = resp.headers.location
            resp.destroy()
            if (!location) throw new UrlFetchError('Pasted image redirect had no target')
            if (hop === ALLOWED_REDIRECTS) {
                throw new UrlFetchError('Too many redirects fetching pasted image')
            }
            url = assertHttpUrl(URL.parse(location, url)?.href ?? '')
            continue
        }
        return resp
    }
    throw new UrlFetchError('Unreachable')
}

export async function fetchRemoteImageBytes(
    rawUrl: string,
): Promise<{ bytes: Buffer; contentType: string }> {
    const resp = await openImageResponse(rawUrl)
    try {
        const status = resp.statusCode ?? 0
        if (status < 200 || status >= 300) {
            throw new UrlFetchError('Pasted image URL returned an error', 502)
        }
        const contentType = (resp.headers['content-type'] || '').split(';')[0].trim()
        if (!contentType.startsWith('image/')) {
            throw new UrlFetchError('Pasted URL is not an image', 415)
        }
        const chunks: Buffer[] = []
        let size = 0
        for await (const chunk of resp) {
            size += chunk.length
            if (size > MAX_IMAGE_BYTES) throw new UrlFetchError('Pasted image is too large', 413)
            chunks.push(chunk)
        }
        if (size === 0) throw new UrlFetchError('Pasted image is empty', 502)
        return { bytes: Buffer.concat(chunks), contentType }
    } finally {
        resp.destroy()
    }
}
