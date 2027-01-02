import { json } from '@sveltejs/kit'
import { isRateLimited, rateLimit } from './rateLimit.js'

type Scope = 'user' | 'workspace'

interface LimitRule {
    name: string
    windowSeconds: number
    envPrefix: string
    defaults: Record<Scope, number>
    what: string
}

const MINUTE = 60
const HOUR = 3600
const DAY = 86_400
const GIB = 1024 ** 3

// Every limit can be overridden with RATE_LIMIT_<prefix>_<USER|WORKSPACE>.
// Setting one to 0 turns that limit off.
export const LIMITS = {
    chatPerMinute: {
        name: 'chat',
        windowSeconds: MINUTE,
        envPrefix: 'RATE_LIMIT_CHAT_PER_MINUTE',
        defaults: { user: 30, workspace: 300 },
        what: 'chat requests',
    },
    uploadCountPerDay: {
        name: 'upload-count',
        windowSeconds: DAY,
        envPrefix: 'RATE_LIMIT_UPLOADS_PER_DAY',
        defaults: { user: 200, workspace: 2000 },
        what: 'file uploads',
    },
    uploadBytesPerDay: {
        name: 'upload-bytes',
        windowSeconds: DAY,
        envPrefix: 'RATE_LIMIT_UPLOAD_BYTES_PER_DAY',
        defaults: { user: GIB, workspace: 10 * GIB },
        what: 'upload volume',
    },
    apiKeysPerDay: {
        name: 'api-key-create',
        windowSeconds: DAY,
        envPrefix: 'RATE_LIMIT_API_KEYS_PER_DAY',
        defaults: { user: 10, workspace: 100 },
        what: 'API key creations',
    },
    sourcesPerHour: {
        name: 'source-create',
        windowSeconds: HOUR,
        envPrefix: 'RATE_LIMIT_SOURCES_PER_HOUR',
        defaults: { user: 20, workspace: 100 },
        what: 'new sources',
    },
    syncsPerHour: {
        name: 'sync-trigger',
        windowSeconds: HOUR,
        envPrefix: 'RATE_LIMIT_SYNCS_PER_HOUR',
        defaults: { user: 60, workspace: 600 },
        what: 'sync triggers',
    },
    // Attempts for each user, and refused logins for each server.
    appLogins: {
        name: 'app-login',
        windowSeconds: 15 * MINUTE,
        envPrefix: 'RATE_LIMIT_APP_LOGINS',
        defaults: { user: 10, workspace: 50 },
        what: 'login attempts',
    },
} as const satisfies Record<string, LimitRule>

function limitFor(rule: LimitRule, scope: Scope): number {
    const name = `${rule.envPrefix}_${scope.toUpperCase()}`
    const raw = process.env[name]
    if (raw === undefined || raw.trim() === '') return rule.defaults[scope]
    const value = /^\d+$/.test(raw.trim()) ? Number(raw) : NaN
    if (!Number.isSafeInteger(value)) {
        throw new Error(`${name} must be a non-negative integer, got "${raw}"`)
    }
    return value
}

function tooManyRequests(rule: LimitRule, resetTime: number): Response {
    const retryAfter = Math.max(1, Math.ceil((resetTime - Date.now()) / 1000))
    return json(
        { error: `Too many ${rule.what}. Try again in ${formatWait(retryAfter)}.` },
        { status: 429, headers: { 'Retry-After': String(retryAfter) } },
    )
}

function formatWait(seconds: number): string {
    if (seconds < 90) return `${seconds} seconds`
    if (seconds < 5400) return `${Math.ceil(seconds / 60)} minutes`
    return `${Math.ceil(seconds / 3600)} hours`
}

/**
 * Charges `amount` against the user's budget and the workspace's budget for
 * this rule. Returns a 429 response if either is spent, otherwise null.
 */
export async function enforceLimit(
    rule: LimitRule,
    userId: string,
    amount = 1,
): Promise<Response | null> {
    const scopes: [Scope, string][] = [
        ['user', `${rule.name}:user:${userId}`],
        ['workspace', `${rule.name}:workspace`],
    ]
    for (const [scope, key] of scopes) {
        const max = limitFor(rule, scope)
        if (max === 0) continue
        const result = await rateLimit(key, max, rule.windowSeconds, amount)
        if (!result.success) return tooManyRequests(rule, result.resetTime)
    }
    return null
}

export interface LoginAttempt {
    /** Why this attempt isn't allowed, or null when it is. */
    refusal: string | null
    countRefusedLogin: () => Promise<void>
}

/** Keeps the connect form from being used to guess the passwords of an app server. */
export async function limitLoginAttempts(userId: string, server: string): Promise<LoginAttempt> {
    const rule = LIMITS.appLogins
    const perUser = limitFor(rule, 'user')
    const perServer = limitFor(rule, 'workspace')
    const serverKey = `${rule.name}:server:${server}`
    const refusal = 'Too many login attempts. Try again in 15 minutes.'
    const countRefusedLogin = async () => {
        if (perServer > 0) await rateLimit(serverKey, perServer, rule.windowSeconds)
    }

    if (perServer > 0 && (await isRateLimited(serverKey, perServer))) {
        return { refusal, countRefusedLogin }
    }
    if (perUser > 0) {
        const result = await rateLimit(`${rule.name}:user:${userId}`, perUser, rule.windowSeconds)
        if (!result.success) return { refusal, countRefusedLogin }
    }
    return { refusal: null, countRefusedLogin }
}
