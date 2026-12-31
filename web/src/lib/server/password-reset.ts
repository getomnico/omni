import { randomBytes, createHash } from 'crypto'
import { getRedisClient } from '$lib/server/redis'
import { userRepository } from '$lib/server/db/users'
import { getEmailProvider } from '$lib/server/email/factory'
import { hashPassword } from '$lib/server/password-utils'
import { invalidateUserSessions } from '$lib/server/auth'
import { revokeAllDesktopDevices } from '$lib/server/desktop'
import { MagicLinkService } from '$lib/server/magicLinks'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { createLogger } from '$lib/server/logger'

const logger = createLogger('password-reset')

const RESET_TTL_SECONDS = 30 * 60
export const RESET_TTL_MINUTES = RESET_TTL_SECONDS / 60
export const MIN_PASSWORD_LENGTH = 8
export const MAX_PASSWORD_LENGTH = 128

const hashToken = (token: string) => createHash('sha256').update(token).digest('hex')
const tokenKey = (tokenHash: string) => `password-reset:${tokenHash}`
const userKey = (userId: string) => `password-reset-user:${userId}`

/**
 * Emails a reset link when the address belongs to an active user with a password. Says nothing
 * either way, so the form can't be used to find out who has an account. A new link replaces any
 * earlier one.
 */
export async function requestPasswordReset(email: string, baseUrl: string): Promise<void> {
    const user = await userRepository.findByEmail(email)
    if (!user || !user.isActive || !user.passwordHash) return

    const provider = await getEmailProvider()
    if (!provider) {
        logger.warn('Password reset requested but no email provider is configured')
        return
    }

    const token = randomBytes(32).toString('base64url')
    const tokenHash = hashToken(token)
    const redis = await getRedisClient()
    const previous = await redis.get(userKey(user.id))
    if (previous) await redis.del(tokenKey(previous))
    await redis.setEx(tokenKey(tokenHash), RESET_TTL_SECONDS, user.id)
    await redis.setEx(userKey(user.id), RESET_TTL_SECONDS, tokenHash)

    const resetUrl = `${baseUrl}/reset-password?token=${encodeURIComponent(token)}`
    await provider.sendPasswordReset(user.email, resetUrl, RESET_TTL_MINUTES)
}

export async function isResetTokenValid(token: string): Promise<boolean> {
    const redis = await getRedisClient()
    return (await redis.exists(tokenKey(hashToken(token)))) === 1
}

export type ResetPasswordResult =
    | { ok: true; userId: string; email: string }
    | { ok: false; reason: 'invalid_token' }

/**
 * Sets a new password from a reset link and signs the user out everywhere. Doesn't sign them in:
 * they sign in with the new password, which still asks for their second factor.
 */
export async function resetPasswordWithToken(
    token: string,
    newPassword: string,
): Promise<ResetPasswordResult> {
    // An admin may turn off password sign-in after a link was sent.
    if (!(await isPasswordAuthEnabled())) return { ok: false, reason: 'invalid_token' }
    const redis = await getRedisClient()
    const tokenHash = hashToken(token)
    const userId = await redis.getDel(tokenKey(tokenHash))
    if (!userId) return { ok: false, reason: 'invalid_token' }
    await redis.del(userKey(userId))

    const user = await userRepository.findById(userId)
    if (!user || !user.isActive) return { ok: false, reason: 'invalid_token' }

    await userRepository.update(userId, {
        passwordHash: await hashPassword(newPassword),
        mustChangePassword: false,
        updatedAt: new Date(),
    })
    await invalidateUserSessions(userId)
    await revokeAllDesktopDevices(userId)
    await MagicLinkService.revokeMagicLinksForUser(userId)
    return { ok: true, userId, email: user.email }
}
