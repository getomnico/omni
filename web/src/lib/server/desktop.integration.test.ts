import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createClient } from 'redis'
import { isHttpError, isRedirect, type RequestEvent } from '@sveltejs/kit'
import { sha256 } from '@oslojs/crypto/sha2'
import { encodeBase64urlNoPadding } from '@oslojs/encoding'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { startTestDb, startTestRedis, stopTestDb, getTestDb, createTestUser } from './db/test-setup'
import type * as schema from './db/schema'

process.env.ENCRYPTION_KEY ??= 'test-encryption-key-that-is-at-least-32-chars'
process.env.ENCRYPTION_SALT ??= 'test-salt-16-chars-min'

let redis: ReturnType<typeof createClient>

// Repositories capture `db` when their module loads, before the test database exists.
vi.mock('$lib/server/db', () => ({
    db: new Proxy({}, { get: (_target, prop) => Reflect.get(getTestDb(), prop) }),
}))
vi.mock('$lib/server/redis', () => ({ getRedisClient: async () => redis }))

const { handleDesktopDeviceAuth, isDesktopDeviceRequest } = await import('./desktop')
const { createSession, generateSessionToken, validateSessionToken } = await import('./auth')
const { afterFactorAdded, enableTotp, resetTwoFactor } = await import('./two-factor')
const { generateTotpSecret } = await import('./two-factor/totp')
const authorizePage = await import('../../routes/(public)/desktop/authorize/+page.server')
const tokenRoute = await import('../../routes/api/desktop/token/+server')
const sessionRoute = await import('../../routes/api/desktop/session/+server')
const deviceRoute = await import('../../routes/api/desktop/device/+server')
const devicesPage = await import('../../routes/(settings)/settings/devices/+page.server')

let db: PostgresJsDatabase<typeof schema>
let userId: string
let clientAddress = 0

beforeAll(async () => {
    db = await startTestDb()
    redis = createClient({ url: await startTestRedis() })
    await redis.connect()
})

afterAll(async () => {
    await redis.quit()
    await stopTestDb()
})

beforeEach(async () => {
    userId = await createTestUser(db)
    // The rate limiter is per address, so each test gets its own.
    clientAddress += 1
})

const REDIRECT_URI = 'http://127.0.0.1:53682/callback'

function pkcePair() {
    const verifier = encodeBase64urlNoPadding(crypto.getRandomValues(new Uint8Array(32)))
    const challenge = encodeBase64urlNoPadding(sha256(new TextEncoder().encode(verifier)))
    return { verifier, challenge }
}

function authorizeParams(challenge: string, overrides: Record<string, string> = {}) {
    return new URLSearchParams({
        redirect_uri: REDIRECT_URI,
        code_challenge: challenge,
        code_challenge_method: 'S256',
        state: 'state-123',
        device_name: "Pat's MacBook",
        platform: 'macos',
        ...overrides,
    })
}

function sessionUser(id: string) {
    return { id, email: `${id}@example.com`, isActive: true }
}

function makeEvent(options: {
    url: string
    method?: string
    headers?: Record<string, string>
    body?: BodyInit
    user?: ReturnType<typeof sessionUser> | null
    cookie?: string
    routeId?: string
}): RequestEvent {
    const url = new URL(options.url)
    const headers = new Headers(options.headers)
    if (options.cookie) headers.set('cookie', `auth-session=${options.cookie}`)
    return {
        url,
        route: { id: options.routeId ?? url.pathname },
        params: {},
        request: new Request(url, {
            method: options.method ?? 'GET',
            headers,
            body: options.body,
        }),
        locals: {
            user: options.user ?? null,
            session: options.user
                ? {
                      id: 'browser-session',
                      userId: options.user.id,
                      secondFactor: false,
                      method: 'password',
                  }
                : null,
        },
        cookies: {
            get: (name: string) => (name === 'auth-session' ? options.cookie : undefined),
            set: () => {},
            delete: () => {},
        },
        getClientAddress: () => `10.0.0.${clientAddress}`,
        setHeaders: () => {},
    } as unknown as RequestEvent
}

async function thrown(fn: () => unknown): Promise<unknown> {
    try {
        await fn()
    } catch (err) {
        return err
    }
    throw new Error('expected a throw')
}

async function allow(challenge: string, overrides: Record<string, string> = {}) {
    const result = await thrown(() =>
        authorizePage.actions.allow(
            makeEvent({
                url: 'http://localhost/desktop/authorize?/allow',
                method: 'POST',
                body: authorizeParams(challenge, overrides),
                user: sessionUser(userId),
            }) as never,
        ),
    )
    if (!isRedirect(result)) throw result
    return new URL(result.location)
}

async function exchange(code: string, codeVerifier: string) {
    const response = await tokenRoute.POST(
        makeEvent({
            url: 'http://localhost/api/desktop/token',
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ code, code_verifier: codeVerifier }),
        }) as never,
    )
    return { status: response.status, body: await response.json() }
}

async function requestSession(deviceToken: string) {
    const event = makeEvent({
        url: 'http://localhost/api/desktop/session',
        method: 'POST',
        headers: { authorization: `Bearer ${deviceToken}` },
        routeId: '/api/desktop/session',
    })
    expect(isDesktopDeviceRequest(event)).toBe(true)
    const response = await handleDesktopDeviceAuth({
        event,
        resolve: (e) => sessionRoute.POST(e as never),
    })
    return { status: response.status, body: await response.json() }
}

async function revokeSelf(deviceToken: string) {
    const event = makeEvent({
        url: 'http://localhost/api/desktop/device',
        method: 'DELETE',
        headers: { authorization: `Bearer ${deviceToken}` },
        routeId: '/api/desktop/device',
    })
    expect(isDesktopDeviceRequest(event)).toBe(true)
    const response = await handleDesktopDeviceAuth({
        event,
        resolve: (e) => deviceRoute.DELETE(e as never),
    })
    return response.status
}

async function connectDevice() {
    const { verifier, challenge } = pkcePair()
    const location = await allow(challenge)
    const code = location.searchParams.get('code')!
    const { body } = await exchange(code, verifier)
    return body as { device_id: string; device_token: string }
}

describe('desktop sign-in', () => {
    it('signs a device in and hands it a working session', async () => {
        const { verifier, challenge } = pkcePair()

        const page = await authorizePage.load(
            makeEvent({
                url: `http://localhost/desktop/authorize?${authorizeParams(challenge)}`,
                user: sessionUser(userId),
            }) as never,
        )
        expect(page).toMatchObject({
            request: { deviceName: "Pat's MacBook", platform: 'macos' },
        })

        const location = await allow(challenge)
        expect(location.origin + location.pathname).toBe(REDIRECT_URI)
        expect(location.searchParams.get('state')).toBe('state-123')
        expect(location.searchParams.get('iss')).toBe('http://localhost:3000')
        const code = location.searchParams.get('code')!

        const token = await exchange(code, verifier)
        expect(token.status).toBe(200)
        expect(token.body.device_token).toMatch(/^omnid_/)
        // The app keeps shared folders per server and account.
        expect(token.body.user_id).toBe(userId)

        const stored = await db.query.devices.findFirst({
            where: (d, { eq }) => eq(d.id, token.body.device_id),
        })
        expect(stored).toMatchObject({ userId, name: "Pat's MacBook", platform: 'macos' })
        expect(stored!.tokenHash).not.toContain(token.body.device_token)

        const session = await requestSession(token.body.device_token)
        expect(session.status).toBe(200)
        expect(session.body.cookie_name).toBe('auth-session')
        expect(new Date(session.body.expires_at).getTime()).toBeGreaterThan(Date.now())

        const validated = await validateSessionToken(session.body.session_token)
        expect(validated.user?.id).toBe(userId)
        expect(validated.session?.deviceId).toBe(token.body.device_id)
    })

    it('sends a signed-out user to login and back', async () => {
        const { challenge } = pkcePair()
        const query = authorizeParams(challenge).toString()
        const result = await thrown(() =>
            authorizePage.load(
                makeEvent({ url: `http://localhost/desktop/authorize?${query}` }) as never,
            ),
        )
        expect(isRedirect(result) && result.location).toBe(
            `/login?redirect_to=${encodeURIComponent(`/desktop/authorize?${query}`)}`,
        )
    })

    it('returns access_denied when the user cancels', async () => {
        const { challenge } = pkcePair()
        const result = await thrown(() =>
            authorizePage.actions.cancel(
                makeEvent({
                    url: 'http://localhost/desktop/authorize?/cancel',
                    method: 'POST',
                    body: authorizeParams(challenge),
                    user: sessionUser(userId),
                }) as never,
            ),
        )
        if (!isRedirect(result)) throw result
        const location = new URL(result.location)
        expect(location.searchParams.get('error')).toBe('access_denied')
        expect(location.searchParams.get('state')).toBe('state-123')
        expect(location.searchParams.get('iss')).toBe('http://localhost:3000')
        expect(location.searchParams.has('code')).toBe(false)
    })

    it.each([
        'http://localhost:53682/callback',
        'https://127.0.0.1:53682/callback',
        'http://127.0.0.1/callback',
        'http://127.0.0.1.evil.example:53682/callback',
        'http://evil.example/callback',
        'http://user@127.0.0.1:53682/callback',
    ])('refuses the redirect address %s', async (redirectUri) => {
        const { challenge } = pkcePair()
        const query = authorizeParams(challenge, { redirect_uri: redirectUri })
        const loadResult = await thrown(() =>
            authorizePage.load(
                makeEvent({
                    url: `http://localhost/desktop/authorize?${query}`,
                    user: sessionUser(userId),
                }) as never,
            ),
        )
        expect(isHttpError(loadResult, 400)).toBe(true)

        const allowResult = await thrown(() => allow(challenge, { redirect_uri: redirectUri }))
        expect(isHttpError(allowResult, 400)).toBe(true)
    })

    it('accepts an IPv6 loopback redirect address', async () => {
        const { challenge } = pkcePair()
        const location = await allow(challenge, { redirect_uri: 'http://[::1]:53682/callback' })
        expect(location.host).toBe('[::1]:53682')
    })

    it('refuses a wrong verifier and spends the code', async () => {
        const { verifier, challenge } = pkcePair()
        const code = (await allow(challenge)).searchParams.get('code')!

        const wrong = await exchange(code, pkcePair().verifier)
        expect(wrong).toEqual({ status: 400, body: { error: 'invalid_grant' } })

        const retry = await exchange(code, verifier)
        expect(retry).toEqual({ status: 400, body: { error: 'invalid_grant' } })
    })

    it('refuses a code that was already used', async () => {
        const { verifier, challenge } = pkcePair()
        const code = (await allow(challenge)).searchParams.get('code')!

        expect((await exchange(code, verifier)).status).toBe(200)
        expect(await exchange(code, verifier)).toEqual({
            status: 400,
            body: { error: 'invalid_grant' },
        })
    })

    it('refuses an expired code', async () => {
        const { verifier, challenge } = pkcePair()
        const code = (await allow(challenge)).searchParams.get('code')!
        const key = `desktop-code:${Buffer.from(sha256(new TextEncoder().encode(code))).toString('hex')}`
        expect(await redis.ttl(key)).toBeGreaterThan(50)
        await redis.pExpire(key, 1)
        await new Promise((r) => setTimeout(r, 20))

        expect(await exchange(code, verifier)).toEqual({
            status: 400,
            body: { error: 'invalid_grant' },
        })
    })
})

describe('desktop device tokens', () => {
    it('are not accepted outside /api/desktop', async () => {
        const { device_token } = await connectDevice()
        const event = makeEvent({
            url: 'http://localhost/api/v1/search',
            method: 'POST',
            headers: { authorization: `Bearer ${device_token}` },
        })
        expect(isDesktopDeviceRequest(event)).toBe(false)
    })

    it('stop working once the device is revoked, along with its sessions', async () => {
        const { device_id, device_token } = await connectDevice()
        const other = await connectDevice()
        const { body } = await requestSession(device_token)
        const otherSession = await requestSession(other.device_token)

        const listed = (await devicesPage.load(
            makeEvent({
                url: 'http://localhost/settings/devices',
                user: sessionUser(userId),
            }) as never,
        )) as { devices: { id: string }[] }
        expect(listed.devices.map((d) => d.id).sort()).toEqual([device_id, other.device_id].sort())

        const form = new FormData()
        form.set('deviceId', device_id)
        await devicesPage.actions.revoke(
            makeEvent({
                url: 'http://localhost/settings/devices?/revoke',
                method: 'POST',
                body: form,
                user: sessionUser(userId),
            }) as never,
        )

        expect((await validateSessionToken(body.session_token)).session).toBeNull()
        expect(await requestSession(device_token)).toEqual({
            status: 401,
            body: { error: 'Invalid or revoked device token' },
        })
        expect((await validateSessionToken(otherSession.body.session_token)).user?.id).toBe(userId)

        const after = (await devicesPage.load(
            makeEvent({
                url: 'http://localhost/settings/devices',
                user: sessionUser(userId),
            }) as never,
        )) as { devices: { id: string }[] }
        expect(after.devices.map((d) => d.id)).toEqual([other.device_id])
    })

    it('cannot be revoked by another user', async () => {
        const { device_id, device_token } = await connectDevice()
        const form = new FormData()
        form.set('deviceId', device_id)
        const result = await devicesPage.actions.revoke(
            makeEvent({
                url: 'http://localhost/settings/devices?/revoke',
                method: 'POST',
                body: form,
                user: sessionUser(await createTestUser(db)),
            }) as never,
        )
        expect(result).toMatchObject({ status: 404 })
        expect((await requestSession(device_token)).status).toBe(200)
    })

    it('can sign itself out', async () => {
        const { device_token } = await connectDevice()
        const other = await connectDevice()
        const { body } = await requestSession(device_token)

        expect(await revokeSelf(device_token)).toBe(204)
        expect((await validateSessionToken(body.session_token)).session).toBeNull()
        expect((await requestSession(device_token)).status).toBe(401)
        expect(await revokeSelf(device_token)).toBe(401)
        expect((await requestSession(other.device_token)).status).toBe(200)
    })
})

describe('a first second factor', () => {
    async function enrollFrom(deviceId: string | null) {
        const session = await createSession(
            generateSessionToken(),
            userId,
            { method: 'password', secondFactor: false, userAgent: null, ip: null },
            deviceId,
        )
        await enableTotp(userId, generateTotpSecret())
        await afterFactorAdded(userId, session, true)
    }

    it('signs out devices that were allowed before it', async () => {
        const { device_token } = await connectDevice()
        const { body } = await requestSession(device_token)

        await enrollFrom(null)

        expect((await requestSession(device_token)).status).toBe(401)
        expect((await validateSessionToken(body.session_token)).session).toBeNull()
    })

    it('keeps the device it was added from', async () => {
        const here = await connectDevice()
        const other = await connectDevice()

        await enrollFrom(here.device_id)

        expect((await requestSession(here.device_token)).status).toBe(200)
        expect((await requestSession(other.device_token)).status).toBe(401)
    })

    it('refuses a code that was handed out before it', async () => {
        const { verifier, challenge } = pkcePair()
        const code = (await allow(challenge)).searchParams.get('code')!

        await enrollFrom(null)

        expect(await exchange(code, verifier)).toEqual({
            status: 400,
            body: { error: 'invalid_grant' },
        })
    })

    it('signs devices out again when an admin resets it', async () => {
        const { device_token } = await connectDevice()
        await resetTwoFactor(userId)
        expect((await requestSession(device_token)).status).toBe(401)
    })
})
