import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { eq } from 'drizzle-orm'
import { createTestUser, getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'

process.env.ENCRYPTION_KEY ??= 'test-encryption-key-that-is-at-least-32-chars'
process.env.ENCRYPTION_SALT ??= 'test-salt-16-chars-min'

// Repositories capture `db` when their module loads, before the test database exists.
vi.mock('$lib/server/db', () => ({
    db: new Proxy({}, { get: (_target, prop) => Reflect.get(getTestDb(), prop) }),
}))
vi.mock('$lib/server/auth', () => ({ invalidateUserSessions: vi.fn() }))

const twoFactor = await import('./index')
const { twoFactorRepository } = await import('$lib/server/db/two-factor')
const { totpCode, totpStep, generateTotpSecret } = await import('./totp')
const { invalidateUserSessions } = await import('$lib/server/auth')

let userId: string

beforeAll(async () => {
    await startTestDb()
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    userId = await createTestUser(getTestDb())
})

async function addPasskey(id: string) {
    await twoFactorRepository.insertPasskey({
        id,
        userId,
        name: 'Test key',
        publicKey: 'cHVibGljLWtleQ',
        counter: 0,
        transports: ['internal'],
    })
}

describe('authenticator app', () => {
    it('stores the secret encrypted and hands out recovery codes the first time', async () => {
        const secret = generateTotpSecret()

        const codes = await twoFactor.enableTotp(userId, secret)

        expect(codes).toHaveLength(10)
        const [row] = await getTestDb()
            .select()
            .from(schema.userTotp)
            .where(eq(schema.userTotp.userId, userId))
        expect(JSON.stringify(row.secret)).not.toContain(secret)
        expect(await twoFactor.getTwoFactorStatus(userId)).toEqual({
            totp: true,
            passkeyCount: 0,
            recoveryCodesLeft: 10,
        })
    })

    it('accepts a code once and refuses the same code again', async () => {
        const secret = generateTotpSecret()
        await twoFactor.enableTotp(userId, secret)
        const code = totpCode(secret, totpStep(new Date()))

        expect(await twoFactor.verifySecondFactorCode(userId, code)).toBe('totp')
        expect(await twoFactor.verifySecondFactorCode(userId, code)).toBeNull()
    })

    it('lets each recovery code in once', async () => {
        const codes = (await twoFactor.enableTotp(userId, generateTotpSecret()))!

        expect(await twoFactor.verifySecondFactorCode(userId, codes[3].toUpperCase())).toBe(
            'recovery_code',
        )
        expect(await twoFactor.verifySecondFactorCode(userId, codes[3])).toBeNull()
        expect((await twoFactor.getTwoFactorStatus(userId)).recoveryCodesLeft).toBe(9)
    })

    it('keeps the recovery codes while a passkey is left, and drops them with the last factor', async () => {
        await twoFactor.enableTotp(userId, generateTotpSecret())
        await addPasskey(`key-${userId}`)

        await twoFactor.disableTotp(userId)
        expect((await twoFactor.getTwoFactorStatus(userId)).recoveryCodesLeft).toBe(10)

        await twoFactor.removePasskey(userId, `key-${userId}`)
        expect(await twoFactor.getTwoFactorStatus(userId)).toEqual({
            totp: false,
            passkeyCount: 0,
            recoveryCodesLeft: 0,
        })
    })

    it("doesn't replace recovery codes when a second factor is added later", async () => {
        await addPasskey(`key-${userId}`)
        await twoFactor.issueRecoveryCodes(userId)

        expect(await twoFactor.enableTotp(userId, generateTotpSecret())).toBeNull()
    })
})

describe('admin reset', () => {
    it('removes every factor and signs the user out', async () => {
        await twoFactor.enableTotp(userId, generateTotpSecret())
        await addPasskey(`key-${userId}`)

        await twoFactor.resetTwoFactor(userId)

        expect(await twoFactor.hasSecondFactor(userId)).toBe(false)
        expect((await twoFactor.getTwoFactorStatus(userId)).recoveryCodesLeft).toBe(0)
        expect(invalidateUserSessions).toHaveBeenCalledWith(userId)
    })

    it("won't remove another user's passkey", async () => {
        const otherUser = await createTestUser(getTestDb())
        await addPasskey(`key-${userId}`)

        expect(await twoFactor.removePasskey(otherUser, `key-${userId}`)).toBe(false)
        expect((await twoFactor.getTwoFactorStatus(userId)).passkeyCount).toBe(1)
    })
})

describe('requirement', () => {
    it('is off until an admin turns it on', async () => {
        expect(await twoFactor.isTwoFactorRequired()).toBe(false)
        await twoFactor.setTwoFactorRequired(true)
        expect(await twoFactor.isTwoFactorRequired()).toBe(true)
        await twoFactor.setTwoFactorRequired(false)
    })
})
