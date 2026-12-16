import { fail, redirect } from '@sveltejs/kit'
import { z } from 'zod'
import { app } from '$lib/server/config'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { getEmailProvider } from '$lib/server/email/factory'
import { requestPasswordReset } from '$lib/server/password-reset'
import { rateLimit } from '$lib/server/rateLimit'
import { logger } from '$lib/server/logger'
import type { Actions, PageServerLoad } from './$types'

const emailSchema = z.string().trim().toLowerCase().email('Enter a valid email address.')

async function resetAvailable(): Promise<boolean> {
    return (await isPasswordAuthEnabled()) && (await getEmailProvider()) !== null
}

export const load: PageServerLoad = async ({ locals }) => {
    if (locals.user) throw redirect(302, '/')
    if (!(await resetAvailable())) throw redirect(302, '/login')
    return {}
}

export const actions: Actions = {
    default: async (event) => {
        if (!(await resetAvailable())) throw redirect(302, '/login')

        const parsed = emailSchema.safeParse((await event.request.formData()).get('email'))
        if (!parsed.success) {
            return fail(400, { error: parsed.error.issues[0].message, email: null })
        }
        const email = parsed.data

        const byIp = await rateLimit(`${event.getClientAddress()}:password-reset`, 5, 15 * 60)
        const byEmail = await rateLimit(`password-reset:${email}`, 3, 60 * 60)
        if (!byIp.success || !byEmail.success) {
            return fail(429, { error: 'Too many requests. Try again later.', email })
        }

        // Not awaited, and failures aren't shown: a slower or different answer would tell the
        // visitor whether the address has an account.
        requestPasswordReset(email, app.publicUrl).catch((error) => {
            logger.error('Failed to send password reset email', error)
        })
        return { sent: true, email }
    },
}
