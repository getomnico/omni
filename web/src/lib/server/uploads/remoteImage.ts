// Server-side fetch for images pasted as remote URLs (Safari web-image
// pastes expose only text/html, never files). The URL comes from user
// content, so this is a classic SSRF foothold: validate scheme, resolve
// every DNS address and reject private/loopback targets, connect only to the
// addresses that passed, follow redirects manually re-validating each hop, cap
// size, and require an image type.

import type { LookupAddress } from 'node:dns'
import { lookup } from 'node:dns/promises'
import { request as httpRequest, type IncomingMessage } from 'node:http'
import { request as httpsRequest } from 'node:https'
import { isIP, type LookupFunction } from 'node:net'
import { promisify } from 'node:util'
import { brotliDecompress, constants, gunzip, inflate, inflateRaw } from 'node:zlib'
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

async function resolvePublic(hostname: string): Promise<LookupAddress[]> {
    // URL keeps the brackets around IPv6 literals.
    const host = hostname.replace(/^\[|\]$/g, '')
    const literal = isIP(host)
    let addresses: LookupAddress[]
    if (literal) {
        addresses = [{ address: host, family: literal }]
    } else {
        try {
            addresses = await lookup(host, { all: true, verbatim: true })
        } catch {
            throw new UrlFetchError('Pasted image host could not be resolved')
        }
    }
    if (addresses.length === 0 || addresses.some((a) => !isPublicIp(a.address))) {
        throw new UrlFetchError('Pasted image host is not a public address')
    }
    return addresses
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
    if (url.username || url.password) {
        throw new UrlFetchError('Pasted image URL must not contain credentials')
    }
    return url
}

// Not fetch(): it looks the name up again, and that answer may differ from the
// checked one. The URL still supplies the Host header and TLS server name.
function get(url: URL, addresses: LookupAddress[]): Promise<IncomingMessage> {
    const pinned: LookupFunction = (_host, options, callback) => {
        if (options.all) callback(null, addresses)
        else callback(null, addresses[0].address, addresses[0].family)
    }
    const send = url.protocol === 'https:' ? httpsRequest : httpRequest
    return new Promise((resolve, reject) => {
        const signal = AbortSignal.timeout(FETCH_TIMEOUT_MS)
        send(
            url,
            {
                // A pooled connection could have been opened to an unchecked address.
                agent: false,
                lookup: pinned,
                signal,
                headers: {
                    accept: 'image/*',
                    'accept-encoding': 'gzip, deflate, br',
                    // Some image hosts refuse requests without one.
                    'user-agent': 'node',
                },
            },
            resolve,
        )
            .on('error', reject)
            .end()
    })
}

async function openImageResponse(rawUrl: string): Promise<IncomingMessage> {
    let url = assertHttpUrl(rawUrl)
    for (let hop = 0; hop <= ALLOWED_REDIRECTS; hop++) {
        const resp = await get(url, await resolvePublic(url.hostname))
        const status = resp.statusCode!
        if (status >= 300 && status < 400) {
            const location = resp.headers.location
            resp.destroy()
            if (!location) throw new UrlFetchError('Pasted image redirect had no target')
            if (hop === ALLOWED_REDIRECTS) {
                throw new UrlFetchError('Too many redirects fetching pasted image')
            }
            url = assertHttpUrl(new URL(location, url).href)
            continue
        }
        return resp
    }
    throw new UrlFetchError('Unreachable')
}

function tooLarge(): UrlFetchError {
    return new UrlFetchError('Pasted image is too large', 413)
}

// The limit applies while reading, so an oversized body is never held in memory.
async function readBody(resp: IncomingMessage): Promise<Buffer> {
    const chunks: Buffer[] = []
    let size = 0
    for await (const chunk of resp as AsyncIterable<Buffer>) {
        size += chunk.length
        if (size > MAX_IMAGE_BYTES) throw tooLarge()
        chunks.push(chunk)
    }
    return Buffer.concat(chunks)
}

// As lenient as fetch(): truncated streams and deflate without a zlib header decode.
async function decode(body: Buffer, encoding: string | undefined): Promise<Buffer> {
    if (encoding === undefined || encoding === 'identity' || body.length === 0) return body
    const zlib = {
        finishFlush: constants.Z_SYNC_FLUSH,
        maxOutputLength: MAX_IMAGE_BYTES,
    }
    try {
        if (encoding === 'gzip' || encoding === 'x-gzip') {
            return await promisify(gunzip)(body, zlib)
        }
        if (encoding === 'deflate') {
            const wrapped = (body[0] & 0x0f) === 0x08
            return await promisify(wrapped ? inflate : inflateRaw)(body, zlib)
        }
        if (encoding === 'br') {
            return await promisify(brotliDecompress)(body, {
                finishFlush: constants.BROTLI_OPERATION_FLUSH,
                maxOutputLength: MAX_IMAGE_BYTES,
            })
        }
    } catch (err) {
        if ((err as NodeJS.ErrnoException).code === 'ERR_BUFFER_TOO_LARGE') throw tooLarge()
        throw err
    }
    throw new UrlFetchError('Pasted image uses an unsupported encoding', 502)
}

export async function fetchRemoteImageBytes(
    rawUrl: string,
): Promise<{ bytes: Buffer; contentType: string }> {
    const resp = await openImageResponse(rawUrl)
    const status = resp.statusCode!
    if (status < 200 || status >= 300) {
        resp.destroy()
        throw new UrlFetchError('Pasted image URL returned an error', 502)
    }
    const contentType = resp.headers['content-type']?.split(';')[0].trim()
    if (!contentType?.startsWith('image/')) {
        resp.destroy()
        throw new UrlFetchError('Pasted URL is not an image', 415)
    }
    const encoding = resp.headers['content-encoding']?.toLowerCase()
    const buffer = await decode(await readBody(resp), encoding)
    if (buffer.length === 0) throw new UrlFetchError('Pasted image is empty', 502)
    return { bytes: buffer, contentType }
}
