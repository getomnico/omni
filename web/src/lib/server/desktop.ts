import { timingSafeEqual } from 'crypto'
import { json, type Handle, type RequestEvent } from '@sveltejs/kit'
import { sha256 } from '@oslojs/crypto/sha2'
import { encodeBase64urlNoPadding, encodeHexLowerCase } from '@oslojs/encoding'
import { getRedisClient } from '$lib/server/redis'
import {
    createSession,
    generateSessionToken,
    invalidateDeviceSessions,
    invalidateSession,
    type Session,
} from '$lib/server/auth'
import {
    deviceRepository,
    isDesktopPlatform,
    type DesktopPlatform,
    type DeviceSummary,
} from '$lib/server/db/devices'
import { getConfig } from '$lib/server/config'
import { isRateLimited, rateLimit } from '$lib/server/rateLimit'
import { publishClose } from '$lib/server/desktopChannel'
import { getUserConfiguration } from '$lib/server/db/userConfiguration'
import { hasSecondFactor } from '$lib/server/two-factor'
import type { UserConfiguration, UserMemoryMode } from '$lib/types/configuration'

export const DEVICE_TOKEN_PREFIX = 'omnid_'

/**
 * What the desktop app may use on this server, reported by /api/desktop/info. Raise it when the
 * app gets something new from the server, so an app that needs it can ask for an upgrade.
 */
export const DESKTOP_API_VERSION = 1
export const DESKTOP_CODE_TTL_SECONDS = 60
const DEVICE_AUTH_FAILURE_LIMIT = 30
const LAST_SEEN_INTERVAL_MS = 60 * 60 * 1000
const MAX_DEVICE_NAME_LENGTH = 100
const MAX_STATE_LENGTH = 512
const CODE_CHALLENGE_PATTERN = /^[A-Za-z0-9_-]{43}$/
const CODE_VERIFIER_PATTERN = /^[A-Za-z0-9._~-]{43,128}$/
const LOOPBACK_PREFIXES = ['http://127.0.0.1:', 'http://[::1]:']

export interface DesktopAuthorizeRequest {
    redirectUri: string
    codeChallenge: string
    state: string
    deviceName: string
    platform: DesktopPlatform
}

export type ParsedAuthorizeRequest =
    | { ok: true; request: DesktopAuthorizeRequest }
    | { ok: false; error: string }

interface PendingDesktopCode {
    userId: string
    /** Whether the user had a second factor, and so had passed it, when they allowed the device. */
    hadSecondFactor: boolean
    codeChallenge: string
    deviceName: string
    platform: DesktopPlatform
}

export type DeviceTokenExchange =
    | { ok: true; deviceId: string; deviceToken: string; userId: string }
    | { ok: false; error: 'invalid_request' | 'invalid_grant' }

export interface DeviceAuthentication {
    deviceId: string
    user: {
        id: string
        email: string
        role: string
        isActive: boolean
        mustChangePassword: boolean
        authMethod: string
        configuration: UserConfiguration
        memoryMode: UserMemoryMode | null
    }
}

const codeKey = (code: string) => `desktop-code:${hashSecret(code)}`

function hashSecret(value: string): string {
    return encodeHexLowerCase(sha256(new TextEncoder().encode(value)))
}

function randomSecret(): string {
    return encodeBase64urlNoPadding(crypto.getRandomValues(new Uint8Array(32)))
}

/** Only an explicit loopback address and port: the app listens there for the redirect. */
export function isLoopbackRedirectUri(value: string): boolean {
    if (!LOOPBACK_PREFIXES.some((prefix) => value.startsWith(prefix))) return false
    let url: URL
    try {
        url = new URL(value)
    } catch {
        return false
    }
    return (
        url.protocol === 'http:' &&
        (url.hostname === '127.0.0.1' || url.hostname === '[::1]') &&
        url.port !== '' &&
        url.username === '' &&
        url.password === ''
    )
}

export function parseAuthorizeRequest(params: {
    get(name: string): string | null
}): ParsedAuthorizeRequest {
    const redirectUri = params.get('redirect_uri')
    const codeChallenge = params.get('code_challenge')
    const codeChallengeMethod = params.get('code_challenge_method')
    const state = params.get('state')
    const deviceName = params.get('device_name')?.trim()
    const platform = params.get('platform')

    if (!redirectUri || !isLoopbackRedirectUri(redirectUri)) {
        return { ok: false, error: 'The app gave a return address that is not on this computer.' }
    }
    if (!codeChallenge || !CODE_CHALLENGE_PATTERN.test(codeChallenge)) {
        return { ok: false, error: 'The sign-in request is missing a valid code challenge.' }
    }
    if (codeChallengeMethod !== null && codeChallengeMethod !== 'S256') {
        return { ok: false, error: 'Only the S256 code challenge method is supported.' }
    }
    if (!state || state.length > MAX_STATE_LENGTH) {
        return { ok: false, error: 'The sign-in request is missing its state.' }
    }
    if (!deviceName || deviceName.length > MAX_DEVICE_NAME_LENGTH) {
        return { ok: false, error: 'The sign-in request is missing a device name.' }
    }
    if (!platform || !isDesktopPlatform(platform)) {
        return { ok: false, error: 'The sign-in request names an unknown platform.' }
    }
    return { ok: true, request: { redirectUri, codeChallenge, state, deviceName, platform } }
}

export function authorizeRedirect(
    request: DesktopAuthorizeRequest,
    params: Record<string, string>,
): string {
    const url = new URL(request.redirectUri)
    for (const [name, value] of Object.entries(params)) {
        url.searchParams.set(name, value)
    }
    url.searchParams.set('state', request.state)
    // RFC 9207: lets the app confirm which server answered.
    url.searchParams.set('iss', new URL(getConfig().app.publicUrl).origin)
    return url.toString()
}

export async function createDesktopCode(
    userId: string,
    request: DesktopAuthorizeRequest,
): Promise<string> {
    const code = randomSecret()
    const pending: PendingDesktopCode = {
        userId,
        hadSecondFactor: await hasSecondFactor(userId),
        codeChallenge: request.codeChallenge,
        deviceName: request.deviceName,
        platform: request.platform,
    }
    const redis = await getRedisClient()
    await redis.setEx(codeKey(code), DESKTOP_CODE_TTL_SECONDS, JSON.stringify(pending))
    return code
}

function parsePendingCode(raw: string): PendingDesktopCode {
    const value: unknown = JSON.parse(raw)
    if (typeof value !== 'object' || value === null) {
        throw new Error('Stored desktop code is not an object')
    }
    const { userId, hadSecondFactor, codeChallenge, deviceName, platform } = value as Record<
        string,
        unknown
    >
    if (
        typeof userId !== 'string' ||
        typeof hadSecondFactor !== 'boolean' ||
        typeof codeChallenge !== 'string' ||
        typeof deviceName !== 'string' ||
        typeof platform !== 'string' ||
        !isDesktopPlatform(platform)
    ) {
        throw new Error('Stored desktop code is malformed')
    }
    return { userId, hadSecondFactor, codeChallenge, deviceName, platform }
}

function verifierMatches(verifier: string, challenge: string): boolean {
    const computed = Buffer.from(
        encodeBase64urlNoPadding(sha256(new TextEncoder().encode(verifier))),
    )
    const expected = Buffer.from(challenge)
    return computed.length === expected.length && timingSafeEqual(computed, expected)
}

/** Redeems a one-time code. The code is spent even when the verifier is wrong. */
export async function exchangeDesktopCode(
    code: string,
    codeVerifier: string,
): Promise<DeviceTokenExchange> {
    if (!CODE_VERIFIER_PATTERN.test(codeVerifier)) {
        return { ok: false, error: 'invalid_request' }
    }
    const redis = await getRedisClient()
    const raw = await redis.getDel(codeKey(code))
    if (!raw) return { ok: false, error: 'invalid_grant' }

    const pending = parsePendingCode(raw)
    if (!verifierMatches(codeVerifier, pending.codeChallenge)) {
        return { ok: false, error: 'invalid_grant' }
    }

    const deviceToken = `${DEVICE_TOKEN_PREFIX}${randomSecret()}`
    const device = await deviceRepository.create(
        pending.userId,
        pending.deviceName,
        pending.platform,
        hashSecret(deviceToken),
    )
    // A first factor added since the user allowed the device signs out every device without one.
    // Checked once the device exists, so that either this or that sign-out sees the other.
    if (!pending.hadSecondFactor && (await hasSecondFactor(pending.userId))) {
        await revokeDesktopDevice(device.id, pending.userId)
        return { ok: false, error: 'invalid_grant' }
    }
    return { ok: true, deviceId: device.id, deviceToken, userId: pending.userId }
}

export async function authenticateDeviceToken(token: string): Promise<DeviceAuthentication | null> {
    const owner = await deviceRepository.findOwnerByTokenHash(hashSecret(token))
    if (!owner || !owner.user.isActive) return null
    // An app that stays open keeps one session for days, so its channel and results count too.
    await deviceRepository.recordSeen(owner.deviceId, new Date(), LAST_SEEN_INTERVAL_MS)

    const configuration = await getUserConfiguration(owner.user.id)
    return {
        deviceId: owner.deviceId,
        user: { ...owner.user, configuration, memoryMode: configuration.memoryMode },
    }
}

/** A device token is only accepted on the desktop routes; it is not an API key. */
export function isDesktopDeviceRequest(event: RequestEvent): boolean {
    return (
        // The matched route, because a path can be spelled in several ways.
        (event.route.id?.startsWith('/api/desktop/') ?? false) &&
        (event.request.headers.get('authorization')?.startsWith(`Bearer ${DEVICE_TOKEN_PREFIX}`) ??
            false)
    )
}

export const handleDesktopDeviceAuth: Handle = async ({ event, resolve }) => {
    // Only failed attempts count: a working device posts a result for every
    // local tool call, which can pass any small per-minute limit.
    const rateLimitKey = `${event.getClientAddress()}:desktop-device-auth`
    if (await isRateLimited(rateLimitKey, DEVICE_AUTH_FAILURE_LIMIT)) {
        return json({ error: 'Too many requests' }, { status: 429 })
    }

    const token = event.request.headers.get('authorization')?.slice('Bearer '.length)
    const result = token ? await authenticateDeviceToken(token) : null
    if (!result) {
        await rateLimit(rateLimitKey, DEVICE_AUTH_FAILURE_LIMIT, 60)
        return json({ error: 'Invalid or revoked device token' }, { status: 401 })
    }

    event.locals.user = result.user
    event.locals.session = null
    event.locals.apiKeyAllowedSources = null
    event.locals.apiKeyScope = null
    event.locals.desktopDeviceId = result.deviceId
    return resolve(event)
}

export async function issueDesktopSession(
    deviceId: string,
    userId: string,
): Promise<{ token: string; session: Session } | null> {
    const token = generateSessionToken()
    // The device was allowed from a session that passed the user's second factor, so its sessions
    // count as having passed it, like a remembered device. Devices allowed before the user had one
    // are signed out when they add it.
    const secondFactor = await hasSecondFactor(userId)
    const session = await createSession(
        token,
        userId,
        { method: 'desktop', secondFactor, userAgent: null, ip: null },
        deviceId,
    )

    // A revoke that ran while the session was being created would have missed it.
    if (await deviceRepository.isRevoked(deviceId)) {
        await invalidateSession(session)
        return null
    }

    await deviceRepository.recordSeen(deviceId, new Date(), LAST_SEEN_INTERVAL_MS)
    return { token, session }
}

export async function listDesktopDevices(userId: string): Promise<DeviceSummary[]> {
    return deviceRepository.listActiveForUser(userId)
}

/**
 * Signs out every desktop device of the user. Called wherever all of a user's sessions end, such as
 * a password reset or deactivation, since a device token would otherwise get new sessions.
 */
export async function revokeAllDesktopDevices(
    userId: string,
    exceptDeviceId: string | null = null,
): Promise<void> {
    for (const deviceId of await deviceRepository.revokeAllForUser(userId, exceptDeviceId)) {
        await invalidateDeviceSessions(deviceId)
        await publishClose(deviceId, 'revoked', null)
    }
}

export async function revokeDesktopDevice(deviceId: string, userId: string): Promise<boolean> {
    const revoked = await deviceRepository.revoke(deviceId, userId)
    if (revoked) {
        await invalidateDeviceSessions(deviceId)
        await publishClose(deviceId, 'revoked', null)
    }
    return revoked
}
