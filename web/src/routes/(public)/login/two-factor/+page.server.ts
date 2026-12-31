import { fail, redirect } from '@sveltejs/kit'
import { userRepository } from '$lib/server/db/users'
import { getTwoFactorStatus, verifySecondFactorCode } from '$lib/server/two-factor'
import {
    clearChallenge,
    getChallenge,
    passChallenge,
    recordFailedAttempt,
} from '$lib/server/two-factor/challenge'
import { rateLimit } from '$lib/server/rateLimit'
import { emitEvent, requestContext, userActor } from '$lib/server/extensions/events'
import type { Actions, PageServerLoad } from './$types'

const EXPIRED = '/login?error=two_factor_expired'

export const load: PageServerLoad = async ({ cookies, locals }) => {
    if (locals.user) throw redirect(302, '/')
    const challenge = await getChallenge(cookies)
    if (!challenge) throw redirect(302, EXPIRED)
    const status = await getTwoFactorStatus(challenge.userId)
    return { totp: status.totp, passkeys: status.passkeyCount > 0 }
}

export const actions: Actions = {
    verify: async (event) => {
        const challenge = await getChallenge(event.cookies)
        if (!challenge) throw redirect(302, EXPIRED)

        const user = await userRepository.findById(challenge.userId)
        if (!user || !user.isActive) {
            await clearChallenge(event.cookies)
            throw redirect(302, EXPIRED)
        }

        const limit = await rateLimit(`2fa:${user.id}`, 10, 15 * 60)
        if (!limit.success) {
            return fail(429, { error: 'Too many attempts. Wait a few minutes and try again.' })
        }

        const code = (await event.request.formData()).get('code')
        if (typeof code !== 'string' || !code.trim()) {
            return fail(400, { error: 'Enter a code.' })
        }

        const kind = await verifySecondFactorCode(user.id, code)
        if (!kind) {
            await emitEvent('auth.login', {
                ...requestContext(event, userActor(user)),
                method: challenge.method,
                success: false,
                reason: 'invalid_second_factor',
                attemptedEmail: user.email,
            })
            if (!(await recordFailedAttempt(event.cookies))) throw redirect(302, EXPIRED)
            return fail(400, { error: "That code didn't work. Check it and try again." })
        }

        await passChallenge(event, challenge)
        await emitEvent('auth.login', {
            ...requestContext(event, userActor(user)),
            method: challenge.method,
            success: true,
            userId: user.id,
        })
        throw redirect(302, '/')
    },
}
