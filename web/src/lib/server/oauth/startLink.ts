import { READ_ONLY_MESSAGE, READ_ONLY_NOTICE } from '$lib/utils/oauth-return'
import { randomBytes, createHash, timingSafeEqual } from 'crypto'
import { ulid } from 'ulid'
import { getRedisClient } from '$lib/server/redis'

// Lets the desktop app run a connector OAuth flow in the system browser, which has no
// workspace session. The app asks for a one-time link while signed in; the browser that
// opens the link is remembered by a cookie, so the callback can finish without a session.

export const START_LINK_TICKET_TTL_SECONDS = 120
// Matches the OAuth state lifetime, so the link outlives any flow it starts.
const LINK_TTL_SECONDS = 15 * 60
export const OAUTH_LINK_COOKIE = 'omni-oauth-link'

const ticketKey = (ticket: string) => `oauth-link-ticket:${sha256Hex(ticket)}`
const linkKey = (linkId: string) => `oauth-link:${linkId}`
const browserKey = (stateToken: string) => `oauth-link-browser:${stateToken}`

export interface StartLinkTicket {
    userId: string
    linkId: string
    params: Record<string, string>
}

export interface StartLinkResult {
    ok: boolean
    sourceId: string | null
    approvalId: string | null
    message: string | null
    /** Where the browser flow would have ended, for the app to show. */
    location: string | null
}

export type StartLinkStatus = { status: 'pending' } | ({ status: 'done' } & StartLinkResult)

interface StoredLink {
    userId: string
    result: StartLinkResult | null
}

interface BrowserBinding {
    linkId: string
    browserKeyHash: string
}

function sha256Hex(value: string): string {
    return createHash('sha256').update(value).digest('hex')
}

function randomToken(): string {
    return randomBytes(32).toString('base64url')
}

function parseRecord(raw: string, what: string): Record<string, unknown> {
    const value: unknown = JSON.parse(raw)
    if (typeof value !== 'object' || value === null || Array.isArray(value)) {
        throw new Error(`Stored ${what} is not an object`)
    }
    return value as Record<string, unknown>
}

function isStringRecord(value: unknown): value is Record<string, string> {
    return (
        typeof value === 'object' &&
        value !== null &&
        !Array.isArray(value) &&
        Object.values(value).every((v) => typeof v === 'string')
    )
}

function parseResult(value: unknown): StartLinkResult | null {
    if (value === null) return null
    if (typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('Stored OAuth link result is malformed')
    }
    const { ok, sourceId, approvalId, message, location } = value as Record<string, unknown>
    const optionalString = (v: unknown) => v === null || typeof v === 'string'
    if (
        typeof ok !== 'boolean' ||
        !optionalString(sourceId) ||
        !optionalString(approvalId) ||
        !optionalString(message) ||
        !optionalString(location)
    ) {
        throw new Error('Stored OAuth link result is malformed')
    }
    return {
        ok,
        sourceId: sourceId as string | null,
        approvalId: approvalId as string | null,
        message: message as string | null,
        location: location as string | null,
    }
}

function parseLink(raw: string): StoredLink {
    const { userId, result } = parseRecord(raw, 'OAuth link')
    if (typeof userId !== 'string') throw new Error('Stored OAuth link is malformed')
    return { userId, result: parseResult(result) }
}

export async function createStartLink(
    userId: string,
    params: Record<string, string>,
): Promise<{ ticket: string; linkId: string }> {
    const ticket = randomToken()
    const linkId = ulid()
    const stored: StartLinkTicket = { userId, linkId, params }
    const link: StoredLink = { userId, result: null }
    const redis = await getRedisClient()
    await redis.setEx(ticketKey(ticket), START_LINK_TICKET_TTL_SECONDS, JSON.stringify(stored))
    await redis.setEx(linkKey(linkId), LINK_TTL_SECONDS, JSON.stringify(link))
    return { ticket, linkId }
}

function parseTicket(raw: string): StartLinkTicket {
    const { userId, linkId, params } = parseRecord(raw, 'OAuth link ticket')
    if (typeof userId !== 'string' || typeof linkId !== 'string' || !isStringRecord(params)) {
        throw new Error('Stored OAuth link ticket is malformed')
    }
    return { userId, linkId, params }
}

/** Reads a ticket without spending it. Returns null when it is unknown, expired or already used. */
export async function peekStartLinkTicket(ticket: string): Promise<StartLinkTicket | null> {
    const redis = await getRedisClient()
    const raw = await redis.get(ticketKey(ticket))
    return raw ? parseTicket(raw) : null
}

/** Spends a ticket. Returns null when it is unknown, expired or already used. */
export async function redeemStartLinkTicket(ticket: string): Promise<StartLinkTicket | null> {
    const redis = await getRedisClient()
    const raw = await redis.getDel(ticketKey(ticket))
    return raw ? parseTicket(raw) : null
}

/**
 * Ties an OAuth state to the browser that redeemed the ticket. Returns the cookie value
 * to set, reusing the browser's existing one so parallel flows don't clobber each other.
 */
export async function bindBrowserToState(
    stateToken: string,
    linkId: string,
    existingBrowserKey: string | undefined,
): Promise<string> {
    const key =
        existingBrowserKey && existingBrowserKey.length >= 32 ? existingBrowserKey : randomToken()
    const binding: BrowserBinding = { linkId, browserKeyHash: sha256Hex(key) }
    const redis = await getRedisClient()
    await redis.setEx(browserKey(stateToken), LINK_TTL_SECONDS, JSON.stringify(binding))
    return key
}

/**
 * Returns the link id when this OAuth state was started from a link in this browser.
 * The binding is spent either way, like the state itself.
 */
export async function claimBrowserBinding(
    stateToken: string,
    browserKeyValue: string | undefined,
): Promise<string | null> {
    if (!browserKeyValue) return null
    const redis = await getRedisClient()
    const raw = await redis.getDel(browserKey(stateToken))
    if (!raw) return null
    const { linkId, browserKeyHash } = parseRecord(raw, 'OAuth browser binding')
    if (typeof linkId !== 'string' || typeof browserKeyHash !== 'string') {
        throw new Error('Stored OAuth browser binding is malformed')
    }
    const expected = Buffer.from(browserKeyHash, 'hex')
    const actual = Buffer.from(sha256Hex(browserKeyValue), 'hex')
    return expected.length === actual.length && timingSafeEqual(expected, actual) ? linkId : null
}

export async function recordStartLinkResult(
    linkId: string,
    result: StartLinkResult,
): Promise<void> {
    const redis = await getRedisClient()
    const raw = await redis.get(linkKey(linkId))
    if (!raw) return
    const link = parseLink(raw)
    await redis.setEx(linkKey(linkId), LINK_TTL_SECONDS, JSON.stringify({ ...link, result }))
}

/** Returns null when the link is unknown, expired or belongs to someone else. */
export async function getStartLinkStatus(
    linkId: string,
    userId: string,
): Promise<StartLinkStatus | null> {
    const redis = await getRedisClient()
    const raw = await redis.get(linkKey(linkId))
    if (!raw) return null
    const link = parseLink(raw)
    if (link.userId !== userId) return null
    return link.result ? { status: 'done', ...link.result } : { status: 'pending' }
}

/** Reads how a flow ended from where the callback would have sent the browser. */
export function resultFromLocation(location: string): StartLinkResult {
    const url = new URL(location, 'http://omni.invalid')
    const local = url.origin === 'http://omni.invalid' ? url.pathname + url.search : null
    if (url.pathname === '/oauth/done') {
        return {
            ok: url.searchParams.get('ok') === 'true',
            sourceId: url.searchParams.get('sourceId'),
            approvalId: url.searchParams.get('approvalId'),
            message:
                url.searchParams.get('notice') === READ_ONLY_NOTICE
                    ? READ_ONLY_MESSAGE
                    : url.searchParams.get('message'),
            location: null,
        }
    }
    const errorCode = url.searchParams.get('error')
    return {
        ok: errorCode === null,
        sourceId: null,
        approvalId: null,
        message:
            errorCode === null
                ? null
                : errorCode === 'oauth_denied'
                  ? 'Access was declined.'
                  : 'The connection did not complete.',
        location: local,
    }
}
