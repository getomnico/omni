import { getRedisClient } from './redis.js'
import { createLogger } from './logger.js'

const logger = createLogger('rate-limit')

export interface RateLimitResult {
    success: boolean
    remaining: number
    resetTime: number
}

// Fixed window counter. The check and the increment run in one Lua call so
// concurrent requests can't both slip under the limit, and a rejected request
// never consumes budget.
const CONSUME_SCRIPT = `
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local amount = tonumber(ARGV[1])
local max = tonumber(ARGV[2])
local windowMs = tonumber(ARGV[3])
local allowed = 0
if cur + amount <= max then
    cur = redis.call('INCRBY', KEYS[1], amount)
    allowed = 1
end
local ttl = redis.call('PTTL', KEYS[1])
if ttl < 0 and cur > 0 then
    redis.call('PEXPIRE', KEYS[1], windowMs)
    ttl = windowMs
end
return {allowed, cur, ttl}
`

export async function rateLimit(
    key: string,
    max: number,
    windowSeconds: number,
    amount = 1,
): Promise<RateLimitResult> {
    const windowMs = windowSeconds * 1000
    try {
        const client = await getRedisClient()
        const reply = (await client.eval(CONSUME_SCRIPT, {
            keys: [`ratelimit:${key}`],
            arguments: [String(amount), String(max), String(windowMs)],
        })) as [number, number, number]
        const [allowed, used, ttlMs] = reply
        return {
            success: allowed === 1,
            remaining: Math.max(0, max - used),
            resetTime: Date.now() + (ttlMs > 0 ? ttlMs : windowMs),
        }
    } catch (err) {
        // These limits only guard against abuse, so an unreachable Redis must
        // not take chat and uploads down with it.
        logger.error('Rate limit check failed, allowing request', err as Error, { key })
        return { success: true, remaining: max, resetTime: Date.now() + windowMs }
    }
}
