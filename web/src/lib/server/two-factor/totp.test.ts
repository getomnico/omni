import { describe, expect, it } from 'vitest'
import { generateTotpSecret, matchTotpCode, totpCode, totpStep, totpUri } from './totp'
import {
    isRecoveryCodeFormat,
    generateRecoveryCodes,
    normalizeRecoveryCode,
} from './recovery-codes'

// The RFC 6238 SHA-1 test key, "12345678901234567890" in base32.
const RFC_SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'

describe('totp', () => {
    it('matches the RFC 6238 test vectors (last six digits)', () => {
        expect(totpCode(RFC_SECRET, totpStep(new Date(59_000)))).toBe('287082')
        expect(totpCode(RFC_SECRET, totpStep(new Date(1_111_111_109_000)))).toBe('081804')
        expect(totpCode(RFC_SECRET, totpStep(new Date(2_000_000_000_000)))).toBe('279037')
    })

    it('accepts the code from one step either side, for clock drift', () => {
        const now = new Date(1_700_000_000_000)
        const step = totpStep(now)
        expect(matchTotpCode(RFC_SECRET, totpCode(RFC_SECRET, step - 1), now, null)).toBe(step - 1)
        expect(matchTotpCode(RFC_SECRET, totpCode(RFC_SECRET, step + 1), now, null)).toBe(step + 1)
        expect(matchTotpCode(RFC_SECRET, totpCode(RFC_SECRET, step - 2), now, null)).toBeNull()
    })

    it("won't accept a code from a step that was already used", () => {
        const now = new Date(1_700_000_000_000)
        const step = totpStep(now)
        const code = totpCode(RFC_SECRET, step)
        expect(matchTotpCode(RFC_SECRET, code, now, step)).toBeNull()
        expect(matchTotpCode(RFC_SECRET, code, now, step - 1)).toBe(step)
    })

    it('rejects input that is not six digits', () => {
        expect(matchTotpCode(RFC_SECRET, '12345', new Date(), null)).toBeNull()
        expect(matchTotpCode(RFC_SECRET, 'abcdef', new Date(), null)).toBeNull()
    })

    it('makes a fresh 160-bit secret and an otpauth URI apps can read', () => {
        const secret = generateTotpSecret()
        expect(secret).toMatch(/^[A-Z2-7]{32}$/)
        expect(generateTotpSecret()).not.toBe(secret)
        const uri = new URL(totpUri(secret, 'a@example.com', 'Omni'))
        expect(uri.protocol).toBe('otpauth:')
        expect(uri.searchParams.get('secret')).toBe(secret)
        expect(uri.searchParams.get('issuer')).toBe('Omni')
    })
})

describe('recovery codes', () => {
    it('makes ten distinct codes in the expected shape', () => {
        const codes = generateRecoveryCodes()
        expect(codes).toHaveLength(10)
        expect(new Set(codes).size).toBe(10)
        for (const code of codes) {
            expect(code).toMatch(/^[a-z2-9]{5}-[a-z2-9]{5}$/)
            expect(isRecoveryCodeFormat(code)).toBe(true)
        }
    })

    it('reads codes typed with spaces or capitals', () => {
        expect(normalizeRecoveryCode(' K7MDQ X3PWE ')).toBe('k7mdqx3pwe')
        expect(isRecoveryCodeFormat('K7MDQ-X3PWE')).toBe(true)
        expect(isRecoveryCodeFormat('123456')).toBe(false)
    })
})
