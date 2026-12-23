import {
    startAuthentication,
    startRegistration,
    WebAuthnError,
    type PublicKeyCredentialCreationOptionsJSON,
    type PublicKeyCredentialRequestOptionsJSON,
} from '@simplewebauthn/browser'

export type PasskeyOutcome<T> = { ok: true; value: T } | { ok: false; error: string | null }

async function errorMessage(response: Response): Promise<string> {
    try {
        const body = (await response.json()) as { message?: unknown }
        if (typeof body.message === 'string') return body.message
    } catch {
        // Not JSON, fall through to the generic message.
    }
    return "That didn't work. Try again."
}

/** Null when the person closed the browser's passkey prompt: nothing to report. */
function ceremonyError(error: unknown): string | null {
    if (error instanceof WebAuthnError && error.code === 'ERROR_CEREMONY_ABORTED') return null
    if (error instanceof Error && error.name === 'NotAllowedError') return null
    if (
        error instanceof WebAuthnError &&
        error.code === 'ERROR_AUTHENTICATOR_PREVIOUSLY_REGISTERED'
    ) {
        return 'This device already has a passkey for your account.'
    }
    return "Your browser couldn't use a passkey. Try again or use another way."
}

async function postJson(url: string, body: unknown): Promise<Response> {
    return fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    })
}

export async function signInWithPasskey(
    mode: 'sign-in' | 'second-factor',
): Promise<PasskeyOutcome<{ redirectTo: string }>> {
    const optionsResponse = await postJson('/auth/passkey/options', { mode })
    if (!optionsResponse.ok) return { ok: false, error: await errorMessage(optionsResponse) }
    const optionsJSON = (await optionsResponse.json()) as PublicKeyCredentialRequestOptionsJSON

    let response
    try {
        response = await startAuthentication({ optionsJSON })
    } catch (error) {
        return { ok: false, error: ceremonyError(error) }
    }

    const verifyResponse = await postJson('/auth/passkey/verify', { response })
    if (!verifyResponse.ok) return { ok: false, error: await errorMessage(verifyResponse) }
    return { ok: true, value: (await verifyResponse.json()) as { redirectTo: string } }
}

export interface PasskeyAdded {
    name: string
    recoveryCodes: string[] | null
}

export async function addPasskey(): Promise<PasskeyOutcome<PasskeyAdded>> {
    const optionsResponse = await postJson('/settings/security/passkeys/options', {})
    if (!optionsResponse.ok) return { ok: false, error: await errorMessage(optionsResponse) }
    const optionsJSON = (await optionsResponse.json()) as PublicKeyCredentialCreationOptionsJSON

    let response
    try {
        response = await startRegistration({ optionsJSON })
    } catch (error) {
        return { ok: false, error: ceremonyError(error) }
    }

    const verifyResponse = await postJson('/settings/security/passkeys', { response })
    if (!verifyResponse.ok) return { ok: false, error: await errorMessage(verifyResponse) }
    return { ok: true, value: (await verifyResponse.json()) as PasskeyAdded }
}
