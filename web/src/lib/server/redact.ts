import type { Handle } from '@sveltejs/kit'

/**
 * Query parameters whose values are credentials: sign-in and magic-link tokens, OAuth codes and
 * state, API keys. Their values never go into logs or traces.
 */
export const SENSITIVE_QUERY_PARAMS = [
    'token',
    'code',
    'state',
    'access_token',
    'refresh_token',
    'id_token',
    'api_key',
    'apikey',
    'key',
    'client_secret',
    'password',
    'secret',
    'sig',
    'signature',
] as const

export const REDACTED = 'REDACTED'

const sensitive = new Set<string>(SENSITIVE_QUERY_PARAMS)

/** The URL's path and query, with the values of sensitive query parameters replaced. */
export function redactedPath(url: URL): string {
    if (!url.search) return url.pathname
    const params = new URLSearchParams(url.search)
    for (const name of new Set(params.keys())) {
        if (sensitive.has(name.toLowerCase())) params.set(name, REDACTED)
    }
    return `${url.pathname}?${params.toString()}`
}

// Pages whose URL carries a one-time credential. Their responses, including the error page, send no
// Referer onward and aren't cached.
const CREDENTIAL_PATHS = new Set(['/auth/token', '/auth/magic-link'])

export const handleCredentialPages: Handle = async ({ event, resolve }) => {
    const response = await resolve(event)
    if (!CREDENTIAL_PATHS.has(event.url.pathname)) return response
    // Some responses, such as fetched ones passed through, have immutable headers.
    const out = new Response(response.body, response)
    out.headers.set('Referrer-Policy', 'no-referrer')
    out.headers.set('Cache-Control', 'no-store')
    return out
}
