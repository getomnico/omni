import type { Cookies, RequestEvent } from '@sveltejs/kit'
import { randomBytes } from 'crypto'
import { sha256 } from '@oslojs/crypto/sha2'
import { encodeHexLowerCase } from '@oslojs/encoding'
import { getRedisClient } from '$lib/server/redis'
import { startSession, type SessionMethod } from '$lib/server/auth'
import { hasSecondFactor } from './index'

const CHALLENGE_COOKIE = 'omni-2fa-challenge'
const CHALLENGE_TTL_SECONDS = 10 * 60
const MAX_ATTEMPTS = 5

export const SECOND_FACTOR_PATH = '/login/two-factor'

/** Methods whose sign-in Omni completes itself and so asks for the user's second factor. */
export type LocalSignInMethod = Extract<SessionMethod, 'password' | 'magic_link'>

export interface SecondFactorChallenge {
    userId: string
    method: LocalSignInMethod
    attempts: number
}

const challengeKey = (token: string) =>
    `2fa-challenge:${encodeHexLowerCase(sha256(new TextEncoder().encode(token)))}`

function parseChallenge(raw: string): SecondFactorChallenge | null {
    const value = JSON.parse(raw) as Partial<SecondFactorChallenge>
    if (
        typeof value.userId !== 'string' ||
        (value.method !== 'password' && value.method !== 'magic_link') ||
        typeof value.attempts !== 'number'
    ) {
        return null
    }
    return { userId: value.userId, method: value.method, attempts: value.attempts }
}

async function beginChallenge(
    cookies: Cookies,
    userId: string,
    method: LocalSignInMethod,
): Promise<void> {
    const token = randomBytes(32).toString('base64url')
    const challenge: SecondFactorChallenge = { userId, method, attempts: 0 }
    const redis = await getRedisClient()
    await redis.setEx(challengeKey(token), CHALLENGE_TTL_SECONDS, JSON.stringify(challenge))
    cookies.set(CHALLENGE_COOKIE, token, {
        path: '/',
        httpOnly: true,
        sameSite: 'lax',
        maxAge: CHALLENGE_TTL_SECONDS,
    })
}

export async function getChallenge(cookies: Cookies): Promise<SecondFactorChallenge | null> {
    const token = cookies.get(CHALLENGE_COOKIE)
    if (!token) return null
    const redis = await getRedisClient()
    const raw = await redis.get(challengeKey(token))
    return raw ? parseChallenge(raw) : null
}

/** Counts a wrong code. Returns false once the challenge is used up and the user must start over. */
export async function recordFailedAttempt(cookies: Cookies): Promise<boolean> {
    const token = cookies.get(CHALLENGE_COOKIE)
    if (!token) return false
    const redis = await getRedisClient()
    const key = challengeKey(token)
    const raw = await redis.get(key)
    const challenge = raw ? parseChallenge(raw) : null
    if (!challenge) return false
    challenge.attempts += 1
    if (challenge.attempts >= MAX_ATTEMPTS) {
        await clearChallenge(cookies)
        return false
    }
    await redis.set(key, JSON.stringify(challenge), { expiration: 'KEEPTTL', condition: 'XX' })
    return true
}

export async function clearChallenge(cookies: Cookies): Promise<void> {
    const token = cookies.get(CHALLENGE_COOKIE)
    if (token) {
        const redis = await getRedisClient()
        await redis.del(challengeKey(token))
    }
    cookies.delete(CHALLENGE_COOKIE, { path: '/' })
}

/**
 * Finishes a password or magic-link sign-in. Users with a second factor get a challenge instead
 * of a session. Returns where to send the browser next.
 */
export async function completeLocalSignIn(
    event: RequestEvent,
    userId: string,
    method: LocalSignInMethod,
): Promise<string> {
    if (await hasSecondFactor(userId)) {
        await beginChallenge(event.cookies, userId, method)
        return SECOND_FACTOR_PATH
    }
    await startSession(event, userId, method, false)
    return '/'
}

/** Ends the challenge and signs the user in, once their second factor checks out. */
export async function passChallenge(
    event: RequestEvent,
    challenge: SecondFactorChallenge,
): Promise<void> {
    await clearChallenge(event.cookies)
    await startSession(event, challenge.userId, challenge.method, true)
}
