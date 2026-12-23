import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const rateLimit = vi.hoisted(() => vi.fn())
vi.mock('./rateLimit.js', () => ({ rateLimit }))

import { enforceLimit, LIMITS } from './limits.js'

describe('enforceLimit', () => {
    beforeEach(() => {
        rateLimit.mockReset()
        rateLimit.mockResolvedValue({ success: true, remaining: 1, resetTime: Date.now() + 1000 })
    })
    afterEach(() => {
        vi.unstubAllEnvs()
    })

    it('charges the user and the workspace with default limits', async () => {
        expect(await enforceLimit(LIMITS.chatPerMinute, 'u1')).toBeNull()
        expect(rateLimit).toHaveBeenCalledWith('chat:user:u1', 30, 60, 1)
        expect(rateLimit).toHaveBeenCalledWith('chat:workspace', 300, 60, 1)
    })

    it('returns 429 with Retry-After when the user is over', async () => {
        rateLimit.mockResolvedValueOnce({
            success: false,
            remaining: 0,
            resetTime: Date.now() + 30_000,
        })
        const res = await enforceLimit(LIMITS.chatPerMinute, 'u1')
        expect(res?.status).toBe(429)
        expect(Number(res?.headers.get('Retry-After'))).toBeGreaterThan(0)
        expect(rateLimit).toHaveBeenCalledTimes(1)
    })

    it('reads overrides from the environment and treats 0 as off', async () => {
        vi.stubEnv('RATE_LIMIT_CHAT_PER_MINUTE_USER', '5')
        vi.stubEnv('RATE_LIMIT_CHAT_PER_MINUTE_WORKSPACE', '0')
        await enforceLimit(LIMITS.chatPerMinute, 'u1')
        expect(rateLimit).toHaveBeenCalledTimes(1)
        expect(rateLimit).toHaveBeenCalledWith('chat:user:u1', 5, 60, 1)
    })

    it('rejects a malformed override', async () => {
        vi.stubEnv('RATE_LIMIT_CHAT_PER_MINUTE_USER', 'lots')
        await expect(enforceLimit(LIMITS.chatPerMinute, 'u1')).rejects.toThrow(
            'RATE_LIMIT_CHAT_PER_MINUTE_USER',
        )
    })

    it('charges upload bytes by amount', async () => {
        await enforceLimit(LIMITS.uploadBytesPerDay, 'u1', 4096)
        expect(rateLimit).toHaveBeenCalledWith('upload-bytes:user:u1', 1024 ** 3, 86_400, 4096)
    })
})
