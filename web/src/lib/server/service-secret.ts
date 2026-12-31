import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { env } from '$env/dynamic/private'

// The same header and names as in shared/src/callers.rs.
export const CALLER_SECRET_HEADER = 'omni-caller-secret'
const SECRET_NAME = 'WEB_SERVICE_SECRET'
const MIN_SECRET_LENGTH = 32

let cached: string | null = null

/**
 * The secret that proves to Omni's other services that a call comes from the
 * web app. Comes from WEB_SERVICE_SECRET, or else from the file with that name
 * in SERVICE_SECRETS_DIR.
 */
export function webServiceSecret(): string {
    if (cached !== null) return cached
    let secret = env.WEB_SERVICE_SECRET?.trim()
    if (!secret) {
        if (!env.SERVICE_SECRETS_DIR) {
            throw new Error(`${SECRET_NAME} or SERVICE_SECRETS_DIR must be set`)
        }
        secret = readFileSync(join(env.SERVICE_SECRETS_DIR, SECRET_NAME), 'utf8').trim()
    }
    if (secret.length < MIN_SECRET_LENGTH) {
        throw new Error(`${SECRET_NAME} must have at least ${MIN_SECRET_LENGTH} characters`)
    }
    cached = secret
    return secret
}

/** Calls the connector manager or the AI service as the web app. */
export function serviceFetch(url: string | URL, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers)
    headers.set(CALLER_SECRET_HEADER, webServiceSecret())
    // A redirect could take the secret to another host.
    return fetch(url, { ...init, headers, redirect: 'error' })
}
