import type { RequestEvent } from '@sveltejs/kit'
import { eq } from 'drizzle-orm'
import { sha256 } from '@oslojs/crypto/sha2'
import { encodeBase64url, encodeHexLowerCase } from '@oslojs/encoding'
import { db } from '$lib/server/db'
import * as table from '$lib/server/db/schema'
import { getRedisClient } from '$lib/server/redis'
import { getConfig } from '$lib/server/config'
import { createLogger } from './logger.js'
import { getUserConfiguration } from './db/userConfiguration.js'
import { userRepository } from './db/users.js'

const config = getConfig()
const logger = createLogger('auth')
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

export interface Session {
    id: string
    userId: string
    expiresAt: Date
    /** Set when the session was issued to a desktop device, so revoking the device ends it. */
    deviceId: string | null
}

export async function createSession(token: string, userId: string, deviceId: string | null = null) {
    const sessionId = encodeHexLowerCase(sha256(new TextEncoder().encode(token)))
    const expiresAt = new Date(Date.now() + SESSION_DURATION_MS)
    const session: Session = {
        id: sessionId,
        userId,
        expiresAt,
        deviceId,
    }

    const redis = await getRedisClient()
    await redis.setEx(
        `session:${sessionId}`,
        Math.floor(SESSION_DURATION_MS / 1000),
        JSON.stringify(session),
    )

    const indexKey = userSessionsKey(userId)
    await redis.sAdd(indexKey, sessionId)
    await redis.expire(indexKey, Math.floor(SESSION_DURATION_MS / 1000))

    if (deviceId) {
        const deviceIndexKey = deviceSessionsKey(deviceId)
        await redis.sAdd(deviceIndexKey, sessionId)
        await redis.expire(deviceIndexKey, Math.floor(SESSION_DURATION_MS / 1000))
    }

    await userRepository.recordLogin(userId, new Date())

    return session
}

export async function validateSessionToken(token: string) {
    const sessionId = encodeHexLowerCase(sha256(new TextEncoder().encode(token)))
    const redis = await getRedisClient()

    const sessionData = await redis.get(`session:${sessionId}`)
    if (!sessionData) {
        return { session: null, user: null }
    }

    const stored = JSON.parse(sessionData)
    // Sessions stored before desktop devices existed have no deviceId.
    const session: Session = {
        id: stored.id,
        userId: stored.userId,
        expiresAt: new Date(stored.expiresAt),
        deviceId: stored.deviceId ?? null,
    }

    const sessionExpired = Date.now() >= session.expiresAt.getTime()
    if (sessionExpired) {
        await redis.del(`session:${sessionId}`)
        return { session: null, user: null }
    }

    // Get user data from database
    const [userResult] = await db
        .select({
            id: table.user.id,
            email: table.user.email,
            role: table.user.role,
            isActive: table.user.isActive,
            mustChangePassword: table.user.mustChangePassword,
        })
        .from(table.user)
        .where(eq(table.user.id, session.userId))

    if (!userResult) {
        await redis.del(`session:${sessionId}`)
        return { session: null, user: null }
    }

    // Sessions created before the per-user index existed cannot be listed, so an inactive
    // user's leftover sessions are dropped here when they are next used.
    if (!userResult.isActive) {
        await redis.del(`session:${sessionId}`)
        return { session: null, user: null }
    }

    // Renew session if it's close to expiry (within 15 days)
    const renewSession = Date.now() >= session.expiresAt.getTime() - DAY_IN_MS * 15
    if (renewSession) {
        session.expiresAt = new Date(Date.now() + SESSION_DURATION_MS)
        await redis.setEx(
            `session:${sessionId}`,
            Math.floor(SESSION_DURATION_MS / 1000),
            JSON.stringify(session),
        )
        await redis.expire(userSessionsKey(session.userId), Math.floor(SESSION_DURATION_MS / 1000))
        if (session.deviceId) {
            await redis.expire(
                deviceSessionsKey(session.deviceId),
                Math.floor(SESSION_DURATION_MS / 1000),
            )
        }
    }

    const userConfiguration = await getUserConfiguration(userResult.id)
    const user = {
        ...userResult,
        configuration: userConfiguration,
        memoryMode: userConfiguration.memoryMode,
    }
    return { session, user }
}

export type SessionValidationResult = Awaited<ReturnType<typeof validateSessionToken>>

export async function invalidateSession(sessionId: string) {
    const redis = await getRedisClient()
    await redis.del(`session:${sessionId}`)
}

export async function invalidateUserSessions(userId: string) {
    const redis = await getRedisClient()
    const indexKey = userSessionsKey(userId)
    const sessionIds = await redis.sMembers(indexKey)
    const keys = [...sessionIds.map((id) => `session:${id}`), indexKey]
    await redis.del(keys)
}

export async function invalidateDeviceSessions(deviceId: string) {
    const redis = await getRedisClient()
    const indexKey = deviceSessionsKey(deviceId)
    const sessionIds = await redis.sMembers(indexKey)
    const keys = [...sessionIds.map((id) => `session:${id}`), indexKey]
    await redis.del(keys)
}

export function setSessionTokenCookie(cookies: any, token: string, expiresAt: Date) {
    cookies.set(sessionCookieName, token, {
        expires: expiresAt,
        path: '/',
        secure: false,
    })
}

export function deleteSessionTokenCookie(cookies: any) {
    cookies.delete(sessionCookieName, {
        path: '/',
    })
}

export async function createUserSession(userId: string) {
    try {
        const token = generateSessionToken()
        const session = await createSession(token, userId)

        return {
            success: true,
            session: {
                token,
                ...session,
            },
        }
    } catch (error) {
        logger.error('Error creating session', error, { userId })
        return {
            success: false,
            error: 'Failed to create session',
        }
    }
}

export async function validateSession(sessionToken: string) {
    const result = await validateSessionToken(sessionToken)
    return result.user ? result : null
}
