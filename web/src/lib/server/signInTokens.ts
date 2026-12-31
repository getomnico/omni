import { createPublicKey, verify, type KeyObject } from 'node:crypto'
import { env } from '$env/dynamic/private'
import { getRedisClient } from '$lib/server/redis'

/**
 * Sign-in with a token from a trusted issuer: another service that already knows who the user is
 * signs a short-lived JWT (EdDSA, Ed25519) naming the user's email, and the browser brings it here.
 * The feature is off unless SIGN_IN_TOKEN_ISSUER and SIGN_IN_TOKEN_PUBLIC_KEY are both set.
 */

// The issuer's clock may run a little ahead of ours.
const CLOCK_SKEW_SECONDS = 30
// Longer-lived tokens are refused even when correctly signed, so a leaked one is useless quickly.
const MAX_LIFETIME_SECONDS = 120

export interface SignInTokenIssuer {
    name: string
    publicKey: KeyObject
}

export interface SignInTokenClaims {
    email: string
    tokenId: string
    expiresAt: number
}

export type SignInTokenFailure =
    | 'malformed'
    | 'bad_signature'
    | 'wrong_issuer'
    | 'wrong_audience'
    | 'expired'
    | 'not_yet_valid'
    | 'lifetime_too_long'
    | 'replayed'

export type SignInTokenResult =
    | { ok: true; claims: SignInTokenClaims }
    | { ok: false; reason: SignInTokenFailure }

interface JwtHeader {
    alg: string
}

interface JwtClaims {
    iss: string
    aud: string
    email: string
    jti: string
    iat: number
    exp: number
}

/** The configured issuer, or null when the feature is off. A half-set or bad config throws. */
export function signInTokenIssuer(): SignInTokenIssuer | null {
    const name = env.SIGN_IN_TOKEN_ISSUER?.trim() || null
    const key = env.SIGN_IN_TOKEN_PUBLIC_KEY?.trim() || null
    if (name === null && key === null) return null
    if (name === null || key === null) {
        throw new Error('Set both SIGN_IN_TOKEN_ISSUER and SIGN_IN_TOKEN_PUBLIC_KEY, or neither')
    }
    return { name, publicKey: parsePublicKey(key) }
}

/**
 * Accepts a PEM public key, or the base64 of its DER form on one line, which is easier to put in an
 * environment variable.
 */
export function parsePublicKey(value: string): KeyObject {
    const publicKey = value.includes('-----BEGIN')
        ? createPublicKey(value)
        : createPublicKey({ key: Buffer.from(value, 'base64'), format: 'der', type: 'spki' })
    if (publicKey.asymmetricKeyType !== 'ed25519') {
        throw new Error('SIGN_IN_TOKEN_PUBLIC_KEY must be an Ed25519 public key')
    }
    return publicKey
}

function decodeJson(part: string): unknown {
    return JSON.parse(Buffer.from(part, 'base64url').toString('utf8'))
}

function isObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseHeader(value: unknown): JwtHeader | null {
    if (!isObject(value) || typeof value.alg !== 'string') return null
    return { alg: value.alg }
}

function parseClaims(value: unknown): JwtClaims | null {
    if (!isObject(value)) return null
    const { iss, aud, email, jti, iat, exp } = value
    if (typeof iss !== 'string' || typeof aud !== 'string') return null
    if (typeof email !== 'string' || !email.includes('@')) return null
    if (typeof jti !== 'string' || jti.length === 0 || jti.length > 128) return null
    if (!Number.isInteger(iat) || !Number.isInteger(exp)) return null
    return { iss, aud, email, jti, iat: iat as number, exp: exp as number }
}

/** Checks everything but replay. `audience` is this install's hostname. */
export function verifySignInToken(
    token: string,
    issuer: SignInTokenIssuer,
    audience: string,
    nowSeconds: number,
): SignInTokenResult {
    const parts = token.split('.')
    if (parts.length !== 3) return { ok: false, reason: 'malformed' }
    const [headerPart, claimsPart, signaturePart] = parts

    let header: JwtHeader | null
    let claims: JwtClaims | null
    try {
        header = parseHeader(decodeJson(headerPart))
        claims = parseClaims(decodeJson(claimsPart))
    } catch {
        return { ok: false, reason: 'malformed' }
    }
    if (header === null || claims === null) return { ok: false, reason: 'malformed' }
    // Only EdDSA: never let the token pick a weaker algorithm, or "none".
    if (header.alg !== 'EdDSA') return { ok: false, reason: 'bad_signature' }

    const signature = Buffer.from(signaturePart, 'base64url')
    const signed = Buffer.from(`${headerPart}.${claimsPart}`, 'utf8')
    if (!verify(null, signed, issuer.publicKey, signature)) {
        return { ok: false, reason: 'bad_signature' }
    }

    if (claims.iss !== issuer.name) return { ok: false, reason: 'wrong_issuer' }
    if (claims.aud.toLowerCase() !== audience.toLowerCase()) {
        return { ok: false, reason: 'wrong_audience' }
    }
    if (claims.exp <= nowSeconds) return { ok: false, reason: 'expired' }
    if (claims.iat > nowSeconds + CLOCK_SKEW_SECONDS) return { ok: false, reason: 'not_yet_valid' }
    if (claims.exp - claims.iat > MAX_LIFETIME_SECONDS) {
        return { ok: false, reason: 'lifetime_too_long' }
    }

    return {
        ok: true,
        claims: { email: claims.email, tokenId: claims.jti, expiresAt: claims.exp },
    }
}

/**
 * Marks the token as used. Returns false if it was used before. The id is kept until the token
 * expires, after which the expiry check refuses it anyway.
 */
export async function claimSignInToken(
    issuer: SignInTokenIssuer,
    claims: SignInTokenClaims,
    nowSeconds: number,
): Promise<boolean> {
    const ttl = Math.max(1, claims.expiresAt - nowSeconds + CLOCK_SKEW_SECONDS)
    const redis = await getRedisClient()
    const stored = await redis.set(`sign-in-token:${issuer.name}:${claims.tokenId}`, '1', {
        NX: true,
        EX: ttl,
    })
    return stored === 'OK'
}
