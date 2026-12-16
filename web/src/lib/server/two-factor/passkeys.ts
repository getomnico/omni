import type { Cookies } from '@sveltejs/kit'
import { randomBytes } from 'crypto'
import {
    generateAuthenticationOptions,
    generateRegistrationOptions,
    verifyAuthenticationResponse,
    verifyRegistrationResponse,
    type AuthenticationResponseJSON,
    type PublicKeyCredentialCreationOptionsJSON,
    type PublicKeyCredentialRequestOptionsJSON,
    type RegistrationResponseJSON,
} from '@simplewebauthn/server'
import { decodeBase64urlIgnorePadding, encodeBase64url } from '@oslojs/encoding'
import { app } from '$lib/server/config'
import { getRedisClient } from '$lib/server/redis'
import { twoFactorRepository } from '$lib/server/db/two-factor'
import { describeUserAgent } from '$lib/user-agent'
import { hasSecondFactor, issueRecoveryCodes } from './index'

const RP_NAME = 'Omni'
const CEREMONY_TTL_SECONDS = 5 * 60
const AUTH_COOKIE = 'omni-passkey-challenge'

// Passkeys are bound to the configured public URL, not to whatever Host header a request carries.
function relyingParty(): { id: string; origin: string } {
    const url = new URL(app.publicUrl)
    return { id: url.hostname, origin: url.origin }
}

const registrationKey = (userId: string) => `passkey-registration:${userId}`
const authenticationKey = (id: string) => `passkey-authentication:${id}`

export async function beginPasskeyRegistration(user: {
    id: string
    email: string
}): Promise<PublicKeyCredentialCreationOptionsJSON> {
    const existing = await twoFactorRepository.listPasskeys(user.id)
    const options = await generateRegistrationOptions({
        rpName: RP_NAME,
        rpID: relyingParty().id,
        userName: user.email,
        userID: new Uint8Array(new TextEncoder().encode(user.id)),
        attestationType: 'none',
        excludeCredentials: existing.map((passkey) => ({
            id: passkey.id,
            transports: passkey.transports,
        })),
        authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
    })
    const redis = await getRedisClient()
    await redis.setEx(registrationKey(user.id), CEREMONY_TTL_SECONDS, options.challenge)
    return options
}

export interface PasskeyRegistrationResult {
    name: string
    /** Set when this passkey turned two-step verification on, to show the user once. */
    recoveryCodes: string[] | null
}

export async function finishPasskeyRegistration(
    userId: string,
    response: RegistrationResponseJSON,
    userAgent: string | null,
): Promise<PasskeyRegistrationResult | null> {
    const redis = await getRedisClient()
    const expectedChallenge = await redis.getDel(registrationKey(userId))
    if (!expectedChallenge) return null

    const { id: rpID, origin } = relyingParty()
    let verification: Awaited<ReturnType<typeof verifyRegistrationResponse>>
    try {
        verification = await verifyRegistrationResponse({
            response,
            expectedChallenge,
            expectedOrigin: origin,
            expectedRPID: rpID,
            requireUserVerification: true,
        })
    } catch {
        return null
    }
    if (!verification.verified) return null

    const { credential, passkeyProviderMetadata } = verification.registrationInfo
    const providerName = passkeyProviderMetadata?.friendlyNames
        ? Object.values(passkeyProviderMetadata.friendlyNames)[0]
        : undefined
    const name = providerName ?? describeUserAgent(userAgent)

    const hadSecondFactor = await hasSecondFactor(userId)
    await twoFactorRepository.insertPasskey({
        id: credential.id,
        userId,
        name,
        publicKey: encodeBase64url(credential.publicKey),
        counter: credential.counter,
        transports: credential.transports ?? [],
    })
    return { name, recoveryCodes: hadSecondFactor ? null : await issueRecoveryCodes(userId) }
}

/**
 * Starts a passkey sign-in. With a user ID it's the second step of a password sign-in and only
 * that user's passkeys are offered; without one the browser lists every passkey for this site.
 */
export async function beginPasskeyAuthentication(
    cookies: Cookies,
    userId: string | null,
): Promise<PublicKeyCredentialRequestOptionsJSON> {
    const allowCredentials = userId
        ? (await twoFactorRepository.listPasskeys(userId)).map((passkey) => ({
              id: passkey.id,
              transports: passkey.transports,
          }))
        : undefined
    const options = await generateAuthenticationOptions({
        rpID: relyingParty().id,
        allowCredentials,
        userVerification: userId ? 'preferred' : 'required',
    })
    const ceremonyId = randomBytes(24).toString('base64url')
    const redis = await getRedisClient()
    await redis.setEx(
        authenticationKey(ceremonyId),
        CEREMONY_TTL_SECONDS,
        JSON.stringify({ challenge: options.challenge, userId }),
    )
    cookies.set(AUTH_COOKIE, ceremonyId, {
        path: '/',
        httpOnly: true,
        sameSite: 'strict',
        maxAge: CEREMONY_TTL_SECONDS,
    })
    return options
}

export interface PasskeyAssertion {
    userId: string
    /** True when the ceremony was the second step of a password sign-in, not a sign-in of its own. */
    secondFactor: boolean
}

interface AuthenticationCeremony {
    challenge: string
    userId: string | null
}

function parseAuthenticationCeremony(raw: string): AuthenticationCeremony {
    const value: unknown = JSON.parse(raw)
    if (typeof value === 'object' && value !== null) {
        const { challenge, userId } = value as Record<string, unknown>
        if (typeof challenge === 'string' && (typeof userId === 'string' || userId === null)) {
            return { challenge, userId }
        }
    }
    throw new Error('Malformed passkey ceremony in Redis')
}

/** Checks a passkey assertion. Returns who it belongs to, or null if it doesn't verify. */
export async function finishPasskeyAuthentication(
    cookies: Cookies,
    response: AuthenticationResponseJSON,
): Promise<PasskeyAssertion | null> {
    const ceremonyId = cookies.get(AUTH_COOKIE)
    cookies.delete(AUTH_COOKIE, { path: '/' })
    if (!ceremonyId) return null

    const redis = await getRedisClient()
    const raw = await redis.getDel(authenticationKey(ceremonyId))
    if (!raw) return null
    const ceremony = parseAuthenticationCeremony(raw)

    const passkey = await twoFactorRepository.findPasskey(response.id)
    if (!passkey) return null
    if (ceremony.userId !== null && passkey.userId !== ceremony.userId) return null

    const { id: rpID, origin } = relyingParty()
    let verified: Awaited<ReturnType<typeof verifyAuthenticationResponse>>
    try {
        verified = await verifyAuthenticationResponse({
            response,
            expectedChallenge: ceremony.challenge,
            expectedOrigin: origin,
            expectedRPID: rpID,
            credential: {
                id: passkey.id,
                publicKey: new Uint8Array(decodeBase64urlIgnorePadding(passkey.publicKey)),
                counter: passkey.counter,
                transports: passkey.transports,
            },
            requireUserVerification: ceremony.userId === null,
        })
    } catch {
        return null
    }
    if (!verified.verified) return null

    await twoFactorRepository.recordPasskeyUse(passkey.id, verified.authenticationInfo.newCounter)
    return { userId: passkey.userId, secondFactor: ceremony.userId !== null }
}
