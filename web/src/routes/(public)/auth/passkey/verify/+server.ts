import { error, json } from '@sveltejs/kit'
import type { AuthenticationResponseJSON } from '@simplewebauthn/server'
import { startSession } from '$lib/server/auth'
import { userRepository } from '$lib/server/db/users'
import { isPasswordAuthEnabled } from '$lib/server/db/auth-providers'
import { getChallenge, passChallenge } from '$lib/server/two-factor/challenge'
import { finishPasskeyAuthentication } from '$lib/server/two-factor/passkeys'
import { anonymousActor, emitEvent, requestContext, userActor } from '$lib/server/extensions/events'
import { readJsonBody } from '$lib/server/request-body'
import type { RequestHandler } from './$types'

function parseAssertion(body: unknown): AuthenticationResponseJSON {
    const response = (body as { response?: unknown } | null)?.response as
        | Partial<AuthenticationResponseJSON>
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
    return response as AuthenticationResponseJSON
}

export const POST: RequestHandler = async (event) => {
    const assertion = parseAssertion(await readJsonBody(event.request))
    const challenge = await getChallenge(event.cookies)

    const result = await finishPasskeyAuthentication(event.cookies, assertion)
    if (!result) {
        await emitEvent('auth.login', {
            ...requestContext(event, anonymousActor),
            method: 'passkey',
            success: false,
            reason: 'invalid_second_factor',
            attemptedEmail: null,
        })
        throw error(401, "That passkey didn't work. Try again or use another way to sign in.")
    }

    const user = await userRepository.findById(result.userId)
    if (!user || !user.isActive) throw error(403, 'This account is deactivated')

    if (result.secondFactor) {
        // The browser was only allowed this user's passkeys, without requiring user verification,
        // so it counts only alongside the password step it was started for.
        if (!challenge || challenge.userId !== user.id) {
            throw error(401, 'Sign in again')
        }
        await passChallenge(event, challenge)
        await emitEvent('auth.login', {
            ...requestContext(event, userActor(user)),
            method: challenge.method,
            success: true,
            userId: user.id,
        })
        return json({ redirectTo: '/' })
    }

    if (!(await isPasswordAuthEnabled())) throw error(403, 'Passkey sign-in is turned off')
    await startSession(event, user.id, 'passkey', true)
    await emitEvent('auth.login', {
        ...requestContext(event, userActor(user)),
        method: 'passkey',
        success: true,
        userId: user.id,
    })
    return json({ redirectTo: '/' })
}
