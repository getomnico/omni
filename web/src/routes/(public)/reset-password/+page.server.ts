import { fail, redirect } from '@sveltejs/kit'
import {
    isResetTokenValid,
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    resetPasswordWithToken,
} from '$lib/server/password-reset'
import { rateLimit } from '$lib/server/rateLimit'
import type { Actions, PageServerLoad } from './$types'
import { emitEvent, requestContext, userActor } from '$lib/server/extensions/events'

export const load: PageServerLoad = async ({ url }) => {
    const token = url.searchParams.get('token')
    const valid = token !== null && (await isResetTokenValid(token))
    return { token: valid ? token : null }
}

export const actions: Actions = {
    default: async (event) => {
        const limit = await rateLimit(
            `${event.getClientAddress()}:password-reset-submit`,
            10,
            15 * 60,
        )
        if (!limit.success) return fail(429, { error: 'Too many attempts. Try again later.' })

        const formData = await event.request.formData()
        const token = formData.get('token')
        const password = formData.get('password')
        const confirm = formData.get('confirmPassword')
        if (
            typeof token !== 'string' ||
            typeof password !== 'string' ||
            typeof confirm !== 'string'
        ) {
            return fail(400, { error: 'Fill in both password fields.' })
        }
        if (password.length < MIN_PASSWORD_LENGTH || password.length > MAX_PASSWORD_LENGTH) {
            return fail(400, {
                error: `Use ${MIN_PASSWORD_LENGTH} to ${MAX_PASSWORD_LENGTH} characters.`,
            })
        }
        if (password !== confirm) {
            return fail(400, { error: "The passwords don't match." })
        }

        const result = await resetPasswordWithToken(token, password)
        if (!result.ok) {
            return fail(400, {
                error: 'This reset link has expired or was already used. Ask for a new one.',
            })
        }
        // The reset link identifies the user, who isn't signed in.
        await emitEvent('user.passwordChanged', {
            ...requestContext(event, userActor({ id: result.userId, email: result.email })),
            userId: result.userId,
            email: result.email,
            method: 'reset_link',
        })
        throw redirect(303, '/login?reset=done')
    },
}
