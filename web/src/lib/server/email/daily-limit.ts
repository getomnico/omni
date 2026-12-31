import { EmailProvider, type EmailResult, type SendEmailParams } from './types'
import { getRedisClient } from '../redis'
import { createLogger } from '../logger.js'

const logger = createLogger('email')

/** Redis key of the count for the UTC day of `now`. The omni-ai service uses the same key. */
export function dailyCountKey(now: Date = new Date()): string {
    return `email:default-sender:${now.toISOString().slice(0, 10)}`
}

/**
 * Wraps the default sender so it sends at most `limit` emails a day, counted
 * in Redis across web and omni-ai. Once the limit is reached the email isn't
 * sent and the caller gets a failed result.
 */
export class DailyLimitedEmailProvider extends EmailProvider {
    constructor(
        private inner: EmailProvider,
        private limit: number,
    ) {
        super()
    }

    async send(params: SendEmailParams): Promise<EmailResult> {
        try {
            const redis = await getRedisClient()
            const key = dailyCountKey()
            const count = await redis.incr(key)
            if (count === 1) await redis.expire(key, 2 * 24 * 60 * 60)
            if (count > this.limit) {
                logger.warn(`Daily email limit of ${this.limit} reached, not sending`)
                return { success: false, error: 'Daily email limit reached' }
            }
        } catch (error) {
            logger.error('Could not check the daily email limit', { error })
            return { success: false, error: 'Failed to send email' }
        }
        return this.inner.send(params)
    }

    testConnection(): Promise<boolean> {
        return this.inner.testConnection()
    }
}
