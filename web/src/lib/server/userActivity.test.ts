import { afterEach, describe, expect, it, vi } from 'vitest'

const { recordActivity } = vi.hoisted(() => ({
    recordActivity: vi.fn(async () => {}),
}))

vi.mock('$lib/server/db/users', () => ({ userRepository: { recordActivity } }))

const { recordUserActivity, ACTIVITY_WRITE_INTERVAL_MS } = await import('./userActivity')

describe('recordUserActivity', () => {
    afterEach(() => {
        recordActivity.mockClear()
    })

    it('writes at most once per interval for the same user', () => {
        const start = new Date('2026-01-01T00:00:00Z')
        recordUserActivity('user-a', start)
        recordUserActivity('user-a', new Date(start.getTime() + 1000))
        recordUserActivity('user-a', new Date(start.getTime() + ACTIVITY_WRITE_INTERVAL_MS - 1))

        expect(recordActivity).toHaveBeenCalledTimes(1)

        recordUserActivity('user-a', new Date(start.getTime() + ACTIVITY_WRITE_INTERVAL_MS))
        expect(recordActivity).toHaveBeenCalledTimes(2)
    })

    it('throttles each user separately', () => {
        const now = new Date('2026-01-02T00:00:00Z')
        recordUserActivity('user-b', now)
        recordUserActivity('user-c', now)

        expect(recordActivity).toHaveBeenCalledTimes(2)
    })
})
