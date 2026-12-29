import { json } from '@sveltejs/kit'
import { exchangeDesktopCode } from '$lib/server/desktop'
import { rateLimit } from '$lib/server/rateLimit'
import type { RequestHandler } from './$types'

interface TokenRequest {
    code: string
    codeVerifier: string
}

function parseTokenRequest(body: unknown): TokenRequest | null {
    if (typeof body !== 'object' || body === null) return null
    const { code, code_verifier: codeVerifier } = body as Record<string, unknown>
    if (typeof code !== 'string' || typeof codeVerifier !== 'string') return null
    return { code, codeVerifier }
}

export const POST: RequestHandler = async ({ request, getClientAddress }) => {
    const rl = await rateLimit(`${getClientAddress()}:desktop-token`, 30, 60)
    if (!rl.success) {
        return json({ error: 'too_many_requests' }, { status: 429 })
    }

    let body: unknown
    try {
        body = await request.json()
    } catch {
        return json({ error: 'invalid_request' }, { status: 400 })
    }
    const parsed = parseTokenRequest(body)
    if (!parsed) {
        return json({ error: 'invalid_request' }, { status: 400 })
    }

    const result = await exchangeDesktopCode(parsed.code, parsed.codeVerifier)
    if (!result.ok) {
        return json({ error: result.error }, { status: 400 })
    }
    return json(
        { device_id: result.deviceId, device_token: result.deviceToken, user_id: result.userId },
        { headers: { 'Cache-Control': 'no-store' } },
    )
}
