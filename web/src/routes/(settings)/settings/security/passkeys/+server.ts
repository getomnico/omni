import { error, json } from '@sveltejs/kit'
import type { RegistrationResponseJSON } from '@simplewebauthn/server'
import { requireActiveUser } from '$lib/server/authHelpers'
import { markSessionSecondFactor } from '$lib/server/auth'
import { finishPasskeyRegistration } from '$lib/server/two-factor/passkeys'
import type { RequestHandler } from './$types'

function parseRegistration(body: unknown): RegistrationResponseJSON {
    const response = (body as { response?: unknown } | null)?.response as
        | Partial<RegistrationResponseJSON>
        | undefined
    if (
        !response ||
        typeof response.id !== 'string' ||
        typeof response.rawId !== 'string' ||
        typeof response.response !== 'object' ||
        response.type !== 'public-key'
    ) {
        throw error(400, 'Malformed passkey response')
    }
    return response as RegistrationResponseJSON
}

export const POST: RequestHandler = async ({ locals, request }) => {
    const { user, session } = requireActiveUser(locals)
    const registration = parseRegistration(await request.json())
    const result = await finishPasskeyRegistration(
        user.id,
        registration,
        request.headers.get('user-agent'),
    )
    if (!result) throw error(400, "Couldn't add the passkey. Try again.")
    await markSessionSecondFactor(session.id)
    return json(result)
}
