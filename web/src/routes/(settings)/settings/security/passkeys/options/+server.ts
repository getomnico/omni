import { error, json } from '@sveltejs/kit'
import { requireActiveUser } from '$lib/server/authHelpers'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { sessionCanAddFactor } from '$lib/server/two-factor'
import { beginPasskeyRegistration } from '$lib/server/two-factor/passkeys'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ locals }) => {
    const { user, session } = requireActiveUser(locals)
    if (!(await isPasswordAuthEnabled())) throw error(403, 'Passkeys are turned off')
    if (!(await sessionCanAddFactor(user, session)))
        throw error(403, 'Sign in again to change this.')
    return json(await beginPasskeyRegistration(user))
}
