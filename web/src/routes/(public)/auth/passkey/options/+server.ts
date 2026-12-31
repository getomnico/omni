import { error, json } from '@sveltejs/kit'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { getChallenge } from '$lib/server/two-factor/challenge'
import { beginPasskeyAuthentication } from '$lib/server/two-factor/passkeys'
import { rateLimit } from '$lib/server/rateLimit'
import { readJsonBody } from '$lib/server/request-body'
import type { RequestHandler } from './$types'

/** Starts a passkey sign-in, either on its own or as the second step after a password. */
export const POST: RequestHandler = async (event) => {
    const limit = await rateLimit(`${event.getClientAddress()}:passkey-options`, 30, 60)
    if (!limit.success) throw error(429, 'Too many requests')

    const body: unknown = await readJsonBody(event.request)
    const mode = (body as { mode?: unknown } | null)?.mode
    if (mode === 'second-factor') {
        const challenge = await getChallenge(event.cookies)
        if (!challenge) throw error(401, 'Sign in again')
        return json(await beginPasskeyAuthentication(event.cookies, challenge.userId))
    }
    if (mode === 'sign-in') {
        if (!(await isPasswordAuthEnabled())) throw error(403, 'Passkey sign-in is turned off')
        return json(await beginPasskeyAuthentication(event.cookies, null))
    }
    throw error(400, 'mode must be sign-in or second-factor')
}
