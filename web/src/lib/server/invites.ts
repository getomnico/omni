import { randomBytes, createHash } from 'crypto'
import { getRedisClient } from '$lib/server/redis'
import { userRepository } from '$lib/server/db/users'
import { getEmailProvider } from '$lib/server/email/factory'
import { hashPassword } from '$lib/server/password-utils'
import { invalidateUserSessions } from '$lib/server/auth'
import { revokeAllDesktopDevices } from '$lib/server/desktop'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { createLogger } from '$lib/server/logger'

const logger = createLogger('invites')

export const INVITE_TTL_DAYS = 7
const INVITE_TTL_SECONDS = INVITE_TTL_DAYS * 24 * 60 * 60

const hashToken = (token: string) => createHash('sha256').update(token).digest('hex')
const tokenKey = (tokenHash: string) => `invite:${tokenHash}`
const userKey = (userId: string) => `invite-user:${userId}`

/** `no_email` means no email provider is set up, so the admin has to share sign-in details. */
export type InviteResult = 'sent' | 'no_email' | 'failed'

async function storeToken(userId: string): Promise<string> {
    const token = randomBytes(32).toString('base64url')
    const tokenHash = hashToken(token)
    const redis = await getRedisClient()
    const previous = await redis.get(userKey(userId))
    if (previous) await redis.del(tokenKey(previous))
    await redis.setEx(tokenKey(tokenHash), INVITE_TTL_SECONDS, userId)
    await redis.setEx(userKey(userId), INVITE_TTL_SECONDS, tokenHash)
    return token
}

/** Drops the user's open invite link, if any. */
export async function revokeInvite(userId: string): Promise<void> {
    const redis = await getRedisClient()
    const tokenHash = await redis.getDel(userKey(userId))
    if (tokenHash) await redis.del(tokenKey(tokenHash))
}

/**
 * Emails a new user an invite. With password sign-in on, the email has a one-time link to choose
 * a password, valid for INVITE_TTL_DAYS. Otherwise it links to the sign-in page. A new invite
 * replaces any earlier link.
 */
export async function sendInvite(
    user: { id: string; email: string },
    baseUrl: string,
    invitedBy: string,
): Promise<InviteResult> {
    try {
        const provider = await getEmailProvider()
        if (!provider) return 'no_email'

        const setsPassword = await isPasswordAuthEnabled()
        const url = setsPassword
            ? `${baseUrl}/accept-invite?token=${encodeURIComponent(await storeToken(user.id))}`
            : `${baseUrl}/login`
        const result = await provider.sendInvite({
            email: user.email,
            url,
            appUrl: baseUrl,
            invitedBy,
            setsPassword,
            expiresInDays: INVITE_TTL_DAYS,
        })
        if (result.success) return 'sent'
        if (setsPassword) await revokeInvite(user.id)
        return 'failed'
    } catch (error) {
        logger.error('Failed to send invite', error)
        return 'failed'
    }
}

/** The email of the user an invite link belongs to, or null when the link is no good. */
export async function findInvitedEmail(token: string): Promise<string | null> {
    const redis = await getRedisClient()
    const userId = await redis.get(tokenKey(hashToken(token)))
    if (!userId) return null
    const user = await userRepository.findById(userId)
    return user && user.isActive ? user.email : null
}

export type AcceptInviteResult = { ok: true } | { ok: false; reason: 'invalid_token' }

/** Sets the invited user's first password. They sign in with it afterwards. */
export async function acceptInvite(token: string, password: string): Promise<AcceptInviteResult> {
    // An admin may turn off password sign-in after the invite was sent.
    if (!(await isPasswordAuthEnabled())) return { ok: false, reason: 'invalid_token' }
    const redis = await getRedisClient()
    const userId = await redis.getDel(tokenKey(hashToken(token)))
    if (!userId) return { ok: false, reason: 'invalid_token' }
    await redis.del(userKey(userId))

    const user = await userRepository.findById(userId)
    if (!user || !user.isActive) return { ok: false, reason: 'invalid_token' }

    await userRepository.update(userId, {
        passwordHash: await hashPassword(password),
        mustChangePassword: false,
        updatedAt: new Date(),
    })
    await invalidateUserSessions(userId)
    await revokeAllDesktopDevices(userId)
    return { ok: true }
}
