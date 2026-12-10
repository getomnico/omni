import { userRepository } from '$lib/server/db/users'
import { createLogger } from '$lib/server/logger.js'

const logger = createLogger('user-activity')

export const ACTIVITY_WRITE_INTERVAL_MS = 5 * 60 * 1000

const lastWriteByUser = new Map<string, number>()

/**
 * Records that a user made an authenticated request. Writes are throttled per user so
 * that ordinary traffic costs at most one small update every few minutes, and never
 * delay the request.
 */
export function recordUserActivity(userId: string, now: Date = new Date()): void {
    const nowMs = now.getTime()
    const lastWrite = lastWriteByUser.get(userId)
    if (lastWrite !== undefined && nowMs - lastWrite < ACTIVITY_WRITE_INTERVAL_MS) {
        return
    }
    lastWriteByUser.set(userId, nowMs)

    userRepository.recordActivity(userId, now, ACTIVITY_WRITE_INTERVAL_MS).catch((err: Error) => {
        lastWriteByUser.delete(userId)
        logger.warn('Failed to record user activity', { userId, error: err.message })
    })
}
