import { fail } from '@sveltejs/kit'
import { renderSVG } from 'uqr'
import { requireActiveUser } from '$lib/server/authHelpers'
import {
    invalidateOtherUserSessions,
    isLocalSignInMethod,
    sessionSignInMethod,
    listUserSessions,
    markSessionSecondFactor,
    revokeUserSession,
    type Session,
} from '$lib/server/auth'
import { userRepository } from '$lib/server/db/users'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { twoFactorRepository } from '$lib/server/db/two-factor'
import { getRedisClient } from '$lib/server/redis'
import {
    afterFactorAdded,
    disableTotp,
    enableTotp,
    hasSecondFactor,
    getTwoFactorStatus,
    isTwoFactorOn,
    isTwoFactorRequired,
    issueRecoveryCodes,
    removePasskey,
    sessionCanAddFactor,
    sessionCanManageFactors,
} from '$lib/server/two-factor'
import { generateTotpSecret, matchTotpCode, totpUri } from '$lib/server/two-factor/totp'
import { describeUserAgent } from '$lib/user-agent'
import { emitTwoFactorChanged } from '$lib/server/extensions/admin-events'
import type { Actions, PageServerLoad } from './$types'

const TOTP_SETUP_TTL_SECONDS = 15 * 60
const totpSetupKey = (userId: string) => `totp-setup:${userId}`

function sessionSummary(session: Session, currentId: string) {
    return {
        id: session.id,
        current: session.id === currentId,
        device: describeUserAgent(session.userAgent),
        ip: session.ip,
        method: session.method,
        createdAt: session.createdAt,
        lastSeenAt: session.lastSeenAt,
    }
}

function canManageFactors(locals: App.Locals): boolean {
    const { user, session } = requireActiveUser(locals)
    return sessionCanManageFactors(user, session)
}

const REAUTH_MESSAGE = 'Sign in again to change this.'

async function leavesRequiredUserWithoutFactor(
    userId: string,
    remaining: { totp: boolean; passkeyCount: number },
): Promise<boolean> {
    return (await isTwoFactorRequired()) && !remaining.totp && remaining.passkeyCount === 0
}

const REQUIRED_MESSAGE =
    'Your admin requires two-step verification. Add another method before removing this one.'

export const load: PageServerLoad = async ({ locals }) => {
    const { user, session } = requireActiveUser(locals)

    const [dbUser, localSignIn, status, passkeys, sessions, required] = await Promise.all([
        userRepository.findById(user.id),
        isPasswordAuthEnabled(),
        getTwoFactorStatus(user.id),
        twoFactorRepository.listPasskeys(user.id),
        listUserSessions(user.id),
        isTwoFactorRequired(),
    ])

    const signedInLocally = isLocalSignInMethod(sessionSignInMethod(user, session))
    return {
        canChangePassword: !!dbUser?.passwordHash,
        // Authenticator apps and passkeys guard Omni's own sign-in; with only SSO left they'd do nothing.
        localSignIn,
        twoFactorOn: isTwoFactorOn(status),
        totp: status.totp,
        recoveryCodesLeft: status.recoveryCodesLeft,
        passkeys: passkeys.map((passkey) => ({
            id: passkey.id,
            name: passkey.name,
            createdAt: passkey.createdAt,
            lastUsedAt: passkey.lastUsedAt,
        })),
        canManageFactors: canManageFactors(locals),
        setupRequired: required && signedInLocally && !session.secondFactor,
        sessions: sessions.map((s) => sessionSummary(s, session.id)),
    }
}

export const actions: Actions = {
    startTotp: async ({ locals }) => {
        const { user, session } = requireActiveUser(locals)
        if (!(await sessionCanAddFactor(user, session))) {
            return fail(403, { error: REAUTH_MESSAGE })
        }
        if (await twoFactorRepository.hasTotp(user.id)) {
            return fail(400, { error: 'Remove the current authenticator app first.' })
        }
        const secret = generateTotpSecret()
        const redis = await getRedisClient()
        await redis.setEx(totpSetupKey(user.id), TOTP_SETUP_TTL_SECONDS, secret)
        const uri = totpUri(secret, user.email, 'Omni')
        return {
            totpSetup: {
                secret,
                qrSvg: renderSVG(uri, { border: 1, whiteColor: '#ffffff', blackColor: '#000000' }),
            },
        }
    },

    confirmTotp: async (event) => {
        const { locals, request } = event
        const { user, session } = requireActiveUser(locals)
        const code = (await request.formData()).get('code')
        if (typeof code !== 'string') return fail(400, { error: 'Enter the 6-digit code.' })

        if (!(await sessionCanAddFactor(user, session))) {
            return fail(403, { error: REAUTH_MESSAGE })
        }
        if (await twoFactorRepository.hasTotp(user.id)) {
            return fail(400, { error: 'Remove the current authenticator app first.' })
        }
        const redis = await getRedisClient()
        const secret = await redis.get(totpSetupKey(user.id))
        if (!secret) return fail(400, { error: 'Setup timed out. Start again.' })

        if (matchTotpCode(secret, code.replace(/\s/g, ''), new Date(), null) === null) {
            return fail(400, {
                error: "That code didn't match. Check the time on your phone and try again.",
            })
        }
        await redis.del(totpSetupKey(user.id))
        const wasFirstFactor = !(await hasSecondFactor(user.id))
        const recoveryCodes = await enableTotp(user.id, secret)
        await emitTwoFactorChanged(event, user, 'authenticator_added', () =>
            hasSecondFactor(user.id),
        )
        await markSessionSecondFactor(session.id)
        await afterFactorAdded(user.id, session, wasFirstFactor)
        return { totpEnabled: true, recoveryCodes }
    },

    disableTotp: async (event) => {
        const { locals } = event
        const { user } = requireActiveUser(locals)
        if (!canManageFactors(locals)) return fail(403, { error: REAUTH_MESSAGE })
        const status = await getTwoFactorStatus(user.id)
        if (await leavesRequiredUserWithoutFactor(user.id, { ...status, totp: false })) {
            return fail(400, { error: REQUIRED_MESSAGE })
        }
        await disableTotp(user.id)
        if (status.totp) {
            await emitTwoFactorChanged(event, user, 'authenticator_removed', () =>
                hasSecondFactor(user.id),
            )
        }
        return { message: 'Authenticator app removed' }
    },

    regenerateRecoveryCodes: async (event) => {
        const { locals } = event
        const { user } = requireActiveUser(locals)
        if (!canManageFactors(locals)) return fail(403, { error: REAUTH_MESSAGE })
        if (!isTwoFactorOn(await getTwoFactorStatus(user.id))) {
            return fail(400, { error: 'Turn on two-step verification first.' })
        }
        const recoveryCodes = await issueRecoveryCodes(user.id)
        await emitTwoFactorChanged(event, user, 'recovery_codes_regenerated', () =>
            hasSecondFactor(user.id),
        )
        return { recoveryCodes }
    },

    deletePasskey: async (event) => {
        const { locals, request } = event
        const { user } = requireActiveUser(locals)
        if (!canManageFactors(locals)) return fail(403, { error: REAUTH_MESSAGE })
        const id = (await request.formData()).get('id')
        if (typeof id !== 'string') return fail(400, { error: 'Missing passkey' })

        const status = await getTwoFactorStatus(user.id)
        const remaining = { totp: status.totp, passkeyCount: status.passkeyCount - 1 }
        if (await leavesRequiredUserWithoutFactor(user.id, remaining)) {
            return fail(400, { error: REQUIRED_MESSAGE })
        }
        if (!(await removePasskey(user.id, id))) return fail(404, { error: 'Passkey not found' })
        await emitTwoFactorChanged(event, user, 'passkey_removed', () => hasSecondFactor(user.id))
        return { message: 'Passkey removed' }
    },

    revokeSession: async ({ locals, request }) => {
        const { user, session } = requireActiveUser(locals)
        const id = (await request.formData()).get('id')
        if (typeof id !== 'string') return fail(400, { error: 'Missing session' })
        if (id === session.id) return fail(400, { error: 'Use Sign out to end this session.' })
        if (!(await revokeUserSession(user.id, id))) {
            return fail(404, { error: 'That session already ended.' })
        }
        return { message: 'Signed out' }
    },

    revokeOtherSessions: async ({ locals }) => {
        const { user, session } = requireActiveUser(locals)
        const ended = await invalidateOtherUserSessions(user.id, session.id)
        return {
            message:
                ended === 1 ? 'Signed out 1 other session' : `Signed out ${ended} other sessions`,
        }
    },
}
