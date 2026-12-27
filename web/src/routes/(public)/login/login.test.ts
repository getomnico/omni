import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/two-factor/challenge', () => ({
    SECOND_FACTOR_PATH: '/login/two-factor',
    completeLocalSignIn: vi.fn(async () => '/'),
}))
vi.mock('$lib/server/email/factory', () => ({ getEmailProvider: vi.fn(async () => null) }))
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

const extension = vi.hoisted(() => ({ id: 'test', signUpClosed: vi.fn(() => false) }))
vi.mock('$lib/server/extensions/registry', () => ({ serverExtensions: [extension] }))

const { actions, load } = await import('./+page.server')
const { SystemFlags } = await import('$lib/server/system-flags')
const { isPasswordAuthEnabled } = await import('$lib/server/db/auth-providers')
const { emitEvent } = await import('$lib/server/extensions/events')
const { userRepository } = await import('$lib/server/db/users')
const { verify } = await import('@node-rs/argon2')
const { completeLocalSignIn } = await import('$lib/server/two-factor/challenge')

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

    it('sends a user with a second factor to the two-step page without signing them in yet', async () => {
        vi.mocked(userRepository.findByEmail).mockResolvedValue(foundUser as never)
        vi.mocked(verify).mockResolvedValue(true)
        vi.mocked(completeLocalSignIn).mockResolvedValueOnce('/login/two-factor')

        await expect(actions.default(makeEvent())).rejects.toMatchObject({
            status: 302,
            location: '/login/two-factor',
        })
        expect(completeLocalSignIn).toHaveBeenCalledWith(expect.anything(), 'user-1', 'password')
        expect(emitEvent).not.toHaveBeenCalled()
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

describe('sign-up link', () => {
    afterEach(() => vi.clearAllMocks())

    async function signUpEnabled() {
        vi.mocked(SystemFlags.isInitialized).mockResolvedValue(true)
        const event = { locals: { user: null }, url: new URL('http://localhost/login') }
        const data = await load(event as unknown as Parameters<typeof load>[0])
        return (data as { signUpEnabled: boolean }).signUpEnabled
    }

    it('shows by default', async () => {
        expect(await signUpEnabled()).toBe(true)
    })

    it('is hidden when an extension closed sign-up', async () => {
        extension.signUpClosed.mockReturnValueOnce(true)
        expect(await signUpEnabled()).toBe(false)
    })

    it('is hidden when password sign-in is off', async () => {
        vi.mocked(isPasswordAuthEnabled).mockResolvedValueOnce(false)
        expect(await signUpEnabled()).toBe(false)
    })
})
