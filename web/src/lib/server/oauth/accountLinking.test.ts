import { beforeEach, describe, expect, it, vi } from 'vitest'

const findByProviderProfile = vi.fn()
const saveCredentials = vi.fn()
const execute = vi.fn()
const createUser = vi.fn(async (_input: unknown) => ({ id: 'user-1' }))
const approvedRows = vi.fn()

vi.mock('../db', () => ({
    db: {
        execute,
        select: () => ({ from: () => ({ where: () => ({ limit: approvedRows }) }) }),
    },
}))
vi.mock('./userCredentials', () => ({
    UserOAuthCredentialsService: {
        findByProviderProfile,
        saveCredentials,
        updateTokens: vi.fn(),
    },
}))
vi.mock('../users', () => ({ createUser, updateUserProfile: vi.fn() }))

const { AccountLinkingService } = await import('./accountLinking')

const row = { id: 'user-1', email: 'ana@acme.com', full_name: 'Ana', role: 'user' }

function signIn(provider: 'google' | 'okta' | 'entra', email: string, email_verified?: boolean) {
    return AccountLinkingService.authenticateOrCreateUser(
        provider,
        { id: 'p-1', email, name: 'Ana', email_verified } as never,
        {} as never,
        {} as never,
    )
}

beforeEach(() => {
    vi.clearAllMocks()
    findByProviderProfile.mockResolvedValue(null)
    execute.mockResolvedValue([])
    approvedRows.mockResolvedValue([{ id: 'd-1' }])
})

/** No user has the address yet; later queries find the new one. */
const noUserYet = () =>
    execute
        .mockResolvedValueOnce([])
        .mockResolvedValueOnce([{ count: '3' }])
        .mockResolvedValue([row])

describe('joining through single sign-on', () => {
    it.each(['google', 'okta', 'entra'] as const)(
        '%s adds a user at an approved domain',
        async (p) => {
            noUserYet()
            await expect(signIn(p, 'ana@acme.com', true)).resolves.toMatchObject({
                isNewUser: true,
            })
            expect(createUser).toHaveBeenCalledWith(expect.objectContaining({ role: 'user' }))
        },
    )

    it('refuses a domain that is not approved', async () => {
        approvedRows.mockResolvedValue([])
        await expect(signIn('google', 'x@other.com', true)).rejects.toThrow('domain')
        expect(createUser).not.toHaveBeenCalled()
    })

    it('refuses a public email domain even when it was approved earlier', async () => {
        await expect(signIn('google', 'x@Gmail.com', true)).rejects.toThrow('domain')
        expect(createUser).not.toHaveBeenCalled()
    })

    it.each([false, undefined])(
        'refuses a Google address that is not verified (%s)',
        async (verified) => {
            execute.mockResolvedValue([row])
            await expect(signIn('google', 'ana@acme.com', verified)).rejects.toThrow('not verified')
            expect(saveCredentials).not.toHaveBeenCalled()
            expect(createUser).not.toHaveBeenCalled()
        },
    )

    it('finds an existing user whatever the case of the address', async () => {
        execute.mockResolvedValue([row])
        await expect(signIn('entra', 'Ana@Acme.com', true)).resolves.toMatchObject({
            isNewUser: false,
            isLinkedAccount: true,
        })
        expect(JSON.stringify(execute.mock.calls[0])).toContain('ana@acme.com')
    })

    it('lets a linked user in when the provider sends no address', async () => {
        findByProviderProfile.mockResolvedValue({ user_id: 'user-1' })
        execute.mockResolvedValue([row])
        await expect(signIn('okta', undefined as never)).resolves.toMatchObject({
            isNewUser: false,
        })
    })

    it('still lets an existing Gmail user in', async () => {
        execute.mockResolvedValue([{ ...row, email: 'ana@gmail.com' }])
        await expect(signIn('google', 'ana@gmail.com', true)).resolves.toMatchObject({
            isNewUser: false,
        })
    })
})
