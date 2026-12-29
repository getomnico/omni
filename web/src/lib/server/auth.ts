import type { Cookies, RequestEvent } from '@sveltejs/kit'
import { eq } from 'drizzle-orm'
import { sha256 } from '@oslojs/crypto/sha2'
import { encodeBase64url, encodeHexLowerCase } from '@oslojs/encoding'
import { db } from '$lib/server/db'
import * as table from '$lib/server/db/schema'
import { getRedisClient } from '$lib/server/redis'
import { getConfig } from '$lib/server/config'
import { getUserConfiguration } from './db/userConfiguration.js'
import { userRepository } from './db/users.js'

const config = getConfig()
const DAY_IN_MS = 1000 * 60 * 60 * 24
const SESSION_DURATION_MS = DAY_IN_MS * config.session.durationDays

export const sessionCookieName = config.session.cookieName

export function generateSessionToken() {
    const bytes = crypto.getRandomValues(new Uint8Array(18))
    const token = encodeBase64url(bytes)
    return token
}

const userSessionsKey = (userId: string) => `user-sessions:${userId}`
const deviceSessionsKey = (deviceId: string) => `device-sessions:${deviceId}`
const sessionKey = (sessionId: string) => `session:${sessionId}`
// Set when a user's sessions are signed out. Sessions from before the per-user index can't be
// found through it, so any of them not yet seen again are refused once this exists.
const unindexedSessionsRevokedKey = (userId: string) => `user-sessions-revoked:${userId}`
const SESSION_TTL_SECONDS = Math.floor(SESSION_DURATION_MS / 1000)
const LAST_SEEN_RESOLUTION_MS = 5 * 60 * 1000

export const SESSION_METHODS = [
    'password',
    'magic_link',
    'passkey',
    'google',
    'okta',
    'entra',
    'sign_in_token',
    'desktop',
] as const
export type SessionMethod = (typeof SESSION_METHODS)[number]

/** Sign-in methods Omni verifies itself, so its own second factors and 2FA policy apply. */
const LOCAL_SESSION_METHODS: ReadonlySet<string> = new Set<SessionMethod>([
    'password',
    'magic_link',
])

export function isLocalSignInMethod(method: string): boolean {
    return LOCAL_SESSION_METHODS.has(method)
}

/**
 * How the user behind a session signed in. A desktop session comes from a device the user allowed
 * in the browser, so it counts as the user's own sign-in method: password users stay under
 * Omni's 2FA policy, SSO users under their identity provider's.
 */
export function sessionSignInMethod(user: { authMethod: string }, session: Session): string {
    if (session.method === 'desktop') return user.authMethod
    return session.method ?? user.authMethod
}

export interface SessionDetails {
    method: SessionMethod
    /** Whether a second factor (or a passkey) was checked when this session started. */
    secondFactor: boolean
    userAgent: string | null
    ip: string | null
}

export interface Session {
    id: string
    userId: string
    expiresAt: Date
    /** Null on sessions created before sign-in details were recorded. */
    createdAt: Date | null
    lastSeenAt: Date | null
    method: SessionMethod | null
    secondFactor: boolean
    userAgent: string | null
    ip: string | null
    /** Set when the session was issued to a desktop device, so revoking the device ends it. */
    deviceId: string | null
}

interface StoredSession {
    id: string
    userId: string
    expiresAt: string
    createdAt?: string
    lastSeenAt?: string
    method?: SessionMethod
    secondFactor?: boolean
    userAgent?: string | null
    ip?: string | null
    deviceId?: string | null
}

function optionalDate(value: unknown): Date | null {
    if (typeof value !== 'string') return null
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? null : date
}

function optionalString(value: unknown): string | null {
    return typeof value === 'string' ? value : null
}

function parseStoredSession(raw: string): Session | null {
    let value: unknown
    try {
        value = JSON.parse(raw)
    } catch {
        return null
    }
    if (typeof value !== 'object' || value === null) return null
    const record = value as Record<string, unknown>
    const expiresAt = optionalDate(record.expiresAt)
    if (typeof record.id !== 'string' || typeof record.userId !== 'string' || !expiresAt) {
        return null
    }
    const method =
        typeof record.method === 'string' &&
        (SESSION_METHODS as readonly string[]).includes(record.method)
            ? (record.method as SessionMethod)
            : null
    return {
        id: record.id,
        userId: record.userId,
        expiresAt,
        createdAt: optionalDate(record.createdAt),
        lastSeenAt: optionalDate(record.lastSeenAt),
        method,
        secondFactor: record.secondFactor === true,
        userAgent: optionalString(record.userAgent),
        ip: optionalString(record.ip),
        deviceId: optionalString(record.deviceId),
    }
}

function serializeSession(session: Session): string {
    const stored: StoredSession = {
        id: session.id,
        userId: session.userId,
        expiresAt: session.expiresAt.toISOString(),
        createdAt: session.createdAt?.toISOString(),
        lastSeenAt: session.lastSeenAt?.toISOString(),
        method: session.method ?? undefined,
        secondFactor: session.secondFactor,
        userAgent: session.userAgent,
        ip: session.ip,
        deviceId: session.deviceId,
    }
    return JSON.stringify(stored)
}

export function sessionIdFromToken(token: string): string {
    return encodeHexLowerCase(sha256(new TextEncoder().encode(token)))
}

export async function createSession(
    token: string,
    userId: string,
    details: SessionDetails,
    deviceId: string | null = null,
): Promise<Session> {
    const now = new Date()
    const session: Session = {
        id: sessionIdFromToken(token),
        userId,
        expiresAt: new Date(now.getTime() + SESSION_DURATION_MS),
        createdAt: now,
        lastSeenAt: now,
        method: details.method,
        secondFactor: details.secondFactor,
        userAgent: details.userAgent,
        ip: details.ip,
        deviceId,
    }

    const redis = await getRedisClient()
    await redis.setEx(sessionKey(session.id), SESSION_TTL_SECONDS, serializeSession(session))

    const indexKey = userSessionsKey(userId)
    await redis.sAdd(indexKey, session.id)
    await redis.expire(indexKey, SESSION_TTL_SECONDS)

    if (deviceId) {
        const deviceIndexKey = deviceSessionsKey(deviceId)
        await redis.sAdd(deviceIndexKey, session.id)
        await redis.expire(deviceIndexKey, SESSION_TTL_SECONDS)
    }

    await userRepository.recordLogin(userId, now)

    return session
}

export function sessionDetailsFromRequest(
    event: RequestEvent,
    method: SessionMethod,
    secondFactor: boolean,
): SessionDetails {
    return {
        method,
        secondFactor,
        userAgent: event.request.headers.get('user-agent'),
        ip: event.getClientAddress(),
    }
}

/** Creates a session for a user who has finished signing in and sets the session cookie. */
export async function startSession(
    event: RequestEvent,
    userId: string,
    method: SessionMethod,
    secondFactor: boolean,
): Promise<Session> {
    const token = generateSessionToken()
    const session = await createSession(
        token,
        userId,
        sessionDetailsFromRequest(event, method, secondFactor),
    )
    setSessionTokenCookie(event.cookies, token, session.expiresAt)
    return session
}

export async function validateSessionToken(token: string) {
    const sessionId = sessionIdFromToken(token)
    const redis = await getRedisClient()

    const sessionData = await redis.get(sessionKey(sessionId))
    if (!sessionData) {
        return { session: null, user: null }
    }

    const session = parseStoredSession(sessionData)
    if (!session || Date.now() >= session.expiresAt.getTime()) {
        await redis.del(sessionKey(sessionId))
        return { session: null, user: null }
    }

    const [userResult] = await db
        .select({
            id: table.user.id,
            email: table.user.email,
            role: table.user.role,
            isActive: table.user.isActive,
            mustChangePassword: table.user.mustChangePassword,
            authMethod: table.user.authMethod,
        })
        .from(table.user)
        .where(eq(table.user.id, session.userId))

    if (!userResult) {
        await redis.del(sessionKey(sessionId))
        return { session: null, user: null }
    }

    // Sessions created before the per-user index existed cannot be listed, so an inactive
    // user's leftover sessions are dropped here when they are next used.
    if (!userResult.isActive) {
        await redis.del(sessionKey(sessionId))
        return { session: null, user: null }
    }

    const now = Date.now()
    let changed = false
    if (session.createdAt === null) {
        if (await redis.exists(unindexedSessionsRevokedKey(session.userId))) {
            await redis.del(sessionKey(sessionId))
            return { session: null, user: null }
        }
        // Bring an old session into the per-user index, so it can be listed and signed out.
        session.createdAt = new Date(now)
        await redis.sAdd(userSessionsKey(session.userId), sessionId)
        changed = true
    }

    const renewSession = now >= session.expiresAt.getTime() - DAY_IN_MS * 15
    if (!session.lastSeenAt || now - session.lastSeenAt.getTime() >= LAST_SEEN_RESOLUTION_MS) {
        session.lastSeenAt = new Date(now)
        changed = true
    }
    // XX: never write back a session that was signed out while this request was running.
    if (renewSession) {
        session.expiresAt = new Date(now + SESSION_DURATION_MS)
        session.lastSeenAt = new Date(now)
        await redis.set(sessionKey(sessionId), serializeSession(session), {
            expiration: { type: 'EX', value: SESSION_TTL_SECONDS },
            condition: 'XX',
        })
        await redis.expire(userSessionsKey(session.userId), SESSION_TTL_SECONDS)
        if (session.deviceId) {
            await redis.expire(deviceSessionsKey(session.deviceId), SESSION_TTL_SECONDS)
        }
    } else if (changed) {
        await redis.set(sessionKey(sessionId), serializeSession(session), {
            expiration: 'KEEPTTL',
            condition: 'XX',
        })
    }

    const userConfiguration = await getUserConfiguration(userResult.id)
    const user = {
        ...userResult,
        configuration: userConfiguration,
        memoryMode: userConfiguration.memoryMode,
    }
    return { session, user }
}

/** Records that the session's user has now passed a second factor, for example by enrolling one. */
export async function markSessionSecondFactor(sessionId: string): Promise<void> {
    const redis = await getRedisClient()
    const raw = await redis.get(sessionKey(sessionId))
    if (!raw) return
    const session = parseStoredSession(raw)
    if (!session) return
    session.secondFactor = true
    await redis.set(sessionKey(sessionId), serializeSession(session), {
        expiration: 'KEEPTTL',
        condition: 'XX',
    })
}

/** The user's live sessions, most recently used first. Drops index entries whose session expired. */
export async function listUserSessions(userId: string): Promise<Session[]> {
    const redis = await getRedisClient()
    const indexKey = userSessionsKey(userId)
    const sessionIds = await redis.sMembers(indexKey)
    if (sessionIds.length === 0) return []

    const values = await redis.mGet(sessionIds.map(sessionKey))
    const sessions: Session[] = []
    const stale: string[] = []
    sessionIds.forEach((id, index) => {
        const raw = values[index]
        const session = raw ? parseStoredSession(raw) : null
        if (session && session.userId === userId && session.expiresAt.getTime() > Date.now()) {
            sessions.push(session)
        } else {
            stale.push(id)
        }
    })
    if (stale.length > 0) await redis.sRem(indexKey, stale)

    const lastUsed = (session: Session) =>
        (session.lastSeenAt ?? session.createdAt ?? new Date(0)).getTime()
    return sessions.sort((a, b) => lastUsed(b) - lastUsed(a))
}

/** Ends one of the user's sessions. Returns false when the user has no session with that ID. */
export async function revokeUserSession(userId: string, sessionId: string): Promise<boolean> {
    const redis = await getRedisClient()
    const raw = await redis.get(sessionKey(sessionId))
    const session = raw ? parseStoredSession(raw) : null
    if (!session || session.userId !== userId) return false
    await redis.del(sessionKey(sessionId))
    await redis.sRem(userSessionsKey(userId), sessionId)
    return true
}

/** Ends every session of the user except the one given. Returns how many were ended. */
export async function invalidateOtherUserSessions(
    userId: string,
    keepSessionId: string,
): Promise<number> {
    const redis = await getRedisClient()
    await redis.setEx(unindexedSessionsRevokedKey(userId), SESSION_TTL_SECONDS, '1')
    const indexKey = userSessionsKey(userId)
    const others = (await redis.sMembers(indexKey)).filter((id) => id !== keepSessionId)
    if (others.length === 0) return 0
    await redis.del(others.map(sessionKey))
    await redis.sRem(indexKey, others)
    return others.length
}

export type SessionValidationResult = Awaited<ReturnType<typeof validateSessionToken>>

export async function invalidateSession(session: Session) {
    const redis = await getRedisClient()
    await redis.del(sessionKey(session.id))
    await redis.sRem(userSessionsKey(session.userId), session.id)
}

export async function invalidateUserSessions(userId: string) {
    const redis = await getRedisClient()
    const indexKey = userSessionsKey(userId)
    await redis.setEx(unindexedSessionsRevokedKey(userId), SESSION_TTL_SECONDS, '1')
    const sessionIds = await redis.sMembers(indexKey)
    const keys = [...sessionIds.map(sessionKey), indexKey]
    await redis.del(keys)
}

export async function invalidateDeviceSessions(deviceId: string) {
    const redis = await getRedisClient()
    const indexKey = deviceSessionsKey(deviceId)
    const sessionIds = await redis.sMembers(indexKey)
    const keys = [...sessionIds.map(sessionKey), indexKey]
    await redis.del(keys)
}

export function setSessionTokenCookie(cookies: Cookies, token: string, expiresAt: Date) {
    cookies.set(sessionCookieName, token, {
        expires: expiresAt,
        path: '/',
        secure: false,
    })
}

export function deleteSessionTokenCookie(cookies: Cookies) {
    cookies.delete(sessionCookieName, {
        path: '/',
    })
}

export async function validateSession(sessionToken: string) {
    const result = await validateSessionToken(sessionToken)
    return result.user ? result : null
}
