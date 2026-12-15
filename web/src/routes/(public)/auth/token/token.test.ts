import { generateKeyPairSync, sign, type KeyObject } from 'node:crypto'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { env, used } = vi.hoisted(() => ({
    env: {} as Record<string, string | undefined>,
    used: new Set<string>(),
}))

vi.mock('$env/dynamic/private', () => ({ env }))
vi.mock('$lib/server/config', () => ({
    getConfig: () => ({ app: { publicUrl: 'https://acme.example.com' } }),
}))
vi.mock('$lib/server/redis', () => ({
    getRedisClient: async () => ({
        set: async (key: string, _value: string, options: { NX: boolean; EX: number }) => {
            expect(options.EX).toBeGreaterThan(0)
            if (options.NX && used.has(key)) return null
            used.add(key)
            return 'OK'
        },
    }),
}))
vi.mock('$lib/server/auth.js', () => ({
    generateSessionToken: () => 'session-token',
    createSession: vi.fn(async () => ({ id: 'session-1', expiresAt: new Date() })),
    setSessionTokenCookie: vi.fn(),
}))
vi.mock('$lib/server/db/users', () => ({ userRepository: { findByEmail: vi.fn() } }))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { GET } = await import('./+server')
const { createSession, setSessionTokenCookie } = await import('$lib/server/auth.js')
const { userRepository } = await import('$lib/server/db/users')
const { emitEvent } = await import('$lib/server/extensions/events')

const issuerKeys = generateKeyPairSync('ed25519')
const otherKeys = generateKeyPairSync('ed25519')

const activeUser = { id: 'user-1', email: 'owner@acme.com', isActive: true }

interface Claims {
    iss: string
    aud: string
    email: string
    jti: string
    iat: number
    exp: number
}

let nextId = 0

function claims(overrides: Partial<Claims> = {}): Claims {
    const now = Math.floor(Date.now() / 1000)
    return {
        iss: 'portal',
        aud: 'acme.example.com',
        email: 'owner@acme.com',
        jti: `token-${nextId++}`,
        iat: now,
        exp: now + 60,
        ...overrides,
    }
}

function signToken(body: Claims, key: KeyObject = issuerKeys.privateKey, alg = 'EdDSA'): string {
    const header = Buffer.from(JSON.stringify({ alg, typ: 'JWT' })).toString('base64url')
    const payload = Buffer.from(JSON.stringify(body)).toString('base64url')
    const signature = sign(null, Buffer.from(`${header}.${payload}`), key).toString('base64url')
    return `${header}.${payload}.${signature}`
}

function call(token: string | null, next?: string) {
    const url = new URL('https://acme.example.com/auth/token')
    if (token !== null) url.searchParams.set('token', token)
    if (next !== undefined) url.searchParams.set('next', next)
    return GET({
        url,
        cookies: {},
        request: new Request(url, { headers: { 'user-agent': 'test-agent' } }),
        locals: { requestId: 'req-1' },
        getClientAddress: () => '10.0.0.1',
    } as unknown as Parameters<typeof GET>[0])
}

describe('sign-in with a token from a trusted issuer', () => {
    beforeEach(() => {
        env.SIGN_IN_TOKEN_ISSUER = 'portal'
        env.SIGN_IN_TOKEN_PUBLIC_KEY = issuerKeys.publicKey
            .export({ format: 'pem', type: 'spki' })
            .toString()
        vi.mocked(userRepository.findByEmail).mockResolvedValue(activeUser as never)
    })
    afterEach(() => {
        vi.clearAllMocks()
        used.clear()
    })

    it('signs in an active user and opens the given path', async () => {
        await expect(call(signToken(claims()), '/chat/abc')).rejects.toMatchObject({
            status: 302,
            location: '/chat/abc',
        })
        expect(createSession).toHaveBeenCalledWith('session-token', 'user-1')
        expect(setSessionTokenCookie).toHaveBeenCalled()
        expect(emitEvent).toHaveBeenCalledWith(
            'auth.login',
            expect.objectContaining({ method: 'sign_in_token', success: true, userId: 'user-1' }),
        )
    })

    it('accepts the key as one line of base64 DER', async () => {
        env.SIGN_IN_TOKEN_PUBLIC_KEY = issuerKeys.publicKey
            .export({ format: 'der', type: 'spki' })
            .toString('base64')
        await expect(call(signToken(claims()))).rejects.toMatchObject({
            status: 302,
            location: '/',
        })
    })

    it('opens the home page when next is not a local path', async () => {
        for (const next of ['https://evil.example', '//evil.example', '/\\evil.example']) {
            await expect(call(signToken(claims()), next)).rejects.toMatchObject({
                status: 302,
                location: '/',
            })
        }
    })

    it('refuses a token used twice', async () => {
        const token = signToken(claims())
        await expect(call(token)).rejects.toMatchObject({ status: 302 })
        await expect(call(token)).rejects.toMatchObject({ status: 400 })
        expect(createSession).toHaveBeenCalledTimes(1)
    })

    it('refuses an expired token', async () => {
        const now = Math.floor(Date.now() / 1000)
        await expect(
            call(signToken(claims({ iat: now - 120, exp: now - 60 }))),
        ).rejects.toMatchObject({ status: 400 })
        expect(createSession).not.toHaveBeenCalled()
    })

    it('refuses a token issued in the future', async () => {
        const now = Math.floor(Date.now() / 1000)
        await expect(
            call(signToken(claims({ iat: now + 300, exp: now + 360 }))),
        ).rejects.toMatchObject({ status: 400 })
    })

    it('refuses a token that lives too long', async () => {
        const now = Math.floor(Date.now() / 1000)
        await expect(call(signToken(claims({ iat: now, exp: now + 3600 })))).rejects.toMatchObject({
            status: 400,
        })
    })

    it('refuses a token for another host', async () => {
        await expect(call(signToken(claims({ aud: 'other.example.com' })))).rejects.toMatchObject({
            status: 400,
        })
        expect(createSession).not.toHaveBeenCalled()
    })

    it('refuses a token from another issuer name', async () => {
        await expect(call(signToken(claims({ iss: 'someone-else' })))).rejects.toMatchObject({
            status: 400,
        })
    })

    it('refuses a token signed with another key', async () => {
        await expect(call(signToken(claims(), otherKeys.privateKey))).rejects.toMatchObject({
            status: 400,
        })
        expect(createSession).not.toHaveBeenCalled()
    })

    it('refuses a token whose claims were changed after signing', async () => {
        const [header, , signature] = signToken(claims()).split('.')
        const forged = Buffer.from(JSON.stringify(claims({ email: 'admin@acme.com' }))).toString(
            'base64url',
        )
        await expect(call(`${header}.${forged}.${signature}`)).rejects.toMatchObject({
            status: 400,
        })
    })

    it('refuses an unsigned token', async () => {
        const header = Buffer.from(JSON.stringify({ alg: 'none' })).toString('base64url')
        const payload = Buffer.from(JSON.stringify(claims())).toString('base64url')
        await expect(call(`${header}.${payload}.`)).rejects.toMatchObject({ status: 400 })
    })

    it('refuses garbage and a missing token', async () => {
        await expect(call('not-a-token')).rejects.toMatchObject({ status: 400 })
        await expect(call('a.b.c')).rejects.toMatchObject({ status: 400 })
        await expect(call(null)).rejects.toMatchObject({ status: 400 })
    })

    it('refuses an unknown user and does not create one', async () => {
        vi.mocked(userRepository.findByEmail).mockResolvedValue(undefined as never)
        await expect(call(signToken(claims()))).rejects.toMatchObject({ status: 403 })
        expect(createSession).not.toHaveBeenCalled()
    })

    it('refuses a deactivated user', async () => {
        vi.mocked(userRepository.findByEmail).mockResolvedValue({
            ...activeUser,
            isActive: false,
        } as never)
        await expect(call(signToken(claims()))).rejects.toMatchObject({ status: 403 })
        expect(createSession).not.toHaveBeenCalled()
    })

    it('is off when the issuer is not set', async () => {
        delete env.SIGN_IN_TOKEN_ISSUER
        delete env.SIGN_IN_TOKEN_PUBLIC_KEY
        await expect(call(signToken(claims()))).rejects.toMatchObject({ status: 404 })
        expect(createSession).not.toHaveBeenCalled()
    })

    it('fails loudly when only half the setting is there', async () => {
        delete env.SIGN_IN_TOKEN_PUBLIC_KEY
        await expect(call(signToken(claims()))).rejects.toThrow(/SIGN_IN_TOKEN_PUBLIC_KEY/)
    })
})
