import { error, json } from '@sveltejs/kit'
import { requireActiveUser } from '$lib/server/authHelpers'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { beginPasskeyRegistration } from '$lib/server/two-factor/passkeys'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ locals }) => {
    const { user } = requireActiveUser(locals)
    if (!(await isPasswordAuthEnabled())) throw error(403, 'Passkeys are turned off')
    return json(await beginPasskeyRegistration(user))
}
