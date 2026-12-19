import { fail, redirect } from '@sveltejs/kit'
import { acceptInvite, findInvitedEmail } from '$lib/server/invites'
import { MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH } from '$lib/server/password-reset'
import { rateLimit } from '$lib/server/rateLimit'
import type { Actions, PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ url }) => {
    const token = url.searchParams.get('token')
    const email = token === null ? null : await findInvitedEmail(token)
    return token !== null && email !== null ? { invite: { token, email } } : { invite: null }
}

export const actions: Actions = {
    default: async (event) => {
        const limit = await rateLimit(`${event.getClientAddress()}:accept-invite`, 10, 15 * 60)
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

        const result = await acceptInvite(token, password)
        if (!result.ok) {
            return fail(400, {
                error: 'This invite link has expired or was already used. Ask your admin to send a new one.',
            })
        }
        throw redirect(303, '/login?invite=done')
    },
}
