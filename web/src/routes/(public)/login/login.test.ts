import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/auth.js', () => ({
    validateSessionToken: vi.fn(),
    setSessionTokenCookie: vi.fn(),
    generateSessionToken: () => 'token',
    createSession: vi.fn(async () => ({ id: 'session-1', expiresAt: new Date() })),
}))
vi.mock('$lib/server/db/users', () => ({ userRepository: { findByEmail: vi.fn() } }))
vi.mock('$lib/server/system-flags', () => ({ SystemFlags: { isInitialized: vi.fn() } }))
vi.mock('$lib/server/db/auth-providers', () => ({
    getGoogleAuthConfig: vi.fn(),
    getOktaAuthConfig: vi.fn(),
    getEntraAuthConfig: vi.fn(),
    isPasswordAuthEnabled: vi.fn(async () => true),
}))
vi.mock('$lib/server/oauth/okta', () => ({ loadOktaOAuthService: vi.fn() }))
vi.mock('$lib/server/oauth/entra', () => ({ loadEntraOAuthService: vi.fn() }))
vi.mock('@node-rs/argon2', () => ({ verify: vi.fn() }))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { actions } = await import('./+page.server')
const { emitEvent } = await import('$lib/server/extensions/events')
const { userRepository } = await import('$lib/server/db/users')
const { verify } = await import('@node-rs/argon2')

const foundUser = {
    id: 'user-1',
    email: 'user@example.com',
    passwordHash: 'hash',
    isActive: true,
}

function makeEvent() {
    const body = new FormData()
    body.set('email', 'user@example.com')
    body.set('password', 'correct-horse')
    return {
        request: new Request('http://localhost/login', {
            method: 'POST',
            body,
            headers: { 'user-agent': 'test-agent' },
        }),
        cookies: {},
        locals: { requestId: 'req-1' },
        getClientAddress: () => '10.0.0.1',
    } as unknown as Parameters<typeof actions.default>[0]
}

const requestFields = {
    occurredAt: expect.any(Date),
    ip: '10.0.0.1',
    userAgent: 'test-agent',
    requestId: 'req-1',
}

describe('password login', () => {
    afterEach(() => vi.clearAllMocks())

    it('emits a successful auth.login with the user as actor', async () => {
        vi.mocked(userRepository.findByEmail).mockResolvedValue(foundUser as never)
        vi.mocked(verify).mockResolvedValue(true)

        await expect(actions.default(makeEvent())).rejects.toMatchObject({ status: 302 })

        expect(emitEvent).toHaveBeenCalledWith('auth.login', {
            ...requestFields,
            actor: { type: 'user', id: 'user-1', email: 'user@example.com' },
            method: 'password',
            success: true,
            userId: 'user-1',
        })
    })

    it('emits a failed auth.login with an anonymous actor on a wrong password', async () => {
        vi.mocked(userRepository.findByEmail).mockResolvedValue(foundUser as never)
        vi.mocked(verify).mockResolvedValue(false)

        const result = await actions.default(makeEvent())

        expect(result).toMatchObject({ status: 400 })
        expect(emitEvent).toHaveBeenCalledTimes(1)
        expect(emitEvent).toHaveBeenCalledWith('auth.login', {
            ...requestFields,
            actor: { type: 'anonymous', id: null, email: null },
            method: 'password',
            success: false,
            reason: 'invalid_password',
            attemptedEmail: 'user@example.com',
        })
    })

    it('refuses a user with no password without checking it', async () => {
        vi.mocked(userRepository.findByEmail).mockResolvedValue({
            ...foundUser,
            passwordHash: '',
        } as never)

        const result = await actions.default(makeEvent())

        expect(result).toMatchObject({ status: 400 })
        expect(verify).not.toHaveBeenCalled()
        expect(emitEvent).toHaveBeenCalledWith(
            'auth.login',
            expect.objectContaining({ success: false, reason: 'invalid_password' }),
        )
    })
})
