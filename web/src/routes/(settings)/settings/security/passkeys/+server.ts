import { error, json } from '@sveltejs/kit'
import type { RegistrationResponseJSON } from '@simplewebauthn/server'
import { requireActiveUser } from '$lib/server/authHelpers'
import { markSessionSecondFactor } from '$lib/server/auth'
import { afterFactorAdded, hasSecondFactor, sessionCanAddFactor } from '$lib/server/two-factor'
import { finishPasskeyRegistration } from '$lib/server/two-factor/passkeys'
import { readJsonBody } from '$lib/server/request-body'
import { emitTwoFactorChanged } from '$lib/server/extensions/admin-events'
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

export const POST: RequestHandler = async (event) => {
    const { locals, request } = event
    const { user, session } = requireActiveUser(locals)
    if (!(await sessionCanAddFactor(user, session)))
        throw error(403, 'Sign in again to change this.')
    const registration = parseRegistration(await readJsonBody(request))
    const wasFirstFactor = !(await hasSecondFactor(user.id))
    const result = await finishPasskeyRegistration(
        user.id,
        registration,
        request.headers.get('user-agent'),
    )
    if (!result) throw error(400, "Couldn't add the passkey. Try again.")
    await emitTwoFactorChanged(event, user, 'passkey_added', () => hasSecondFactor(user.id))
    await markSessionSecondFactor(session.id)
    await afterFactorAdded(user.id, session, wasFirstFactor)
    return json(result)
}
