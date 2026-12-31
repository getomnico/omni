import { randomInt } from 'crypto'

export const RECOVERY_CODE_COUNT = 10
// No 0/o, 1/l/i, so codes read back from paper without mistakes.
const ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'
const GROUP_LENGTH = 5

function randomGroup(): string {
    let group = ''
    for (let i = 0; i < GROUP_LENGTH; i++) group += ALPHABET[randomInt(ALPHABET.length)]
    return group
}

/** Codes look like `k7mdq-x3pwe`: about 49 bits each, hashed with Argon2 before storage. */
export function generateRecoveryCodes(): string[] {
    return Array.from({ length: RECOVERY_CODE_COUNT }, () => `${randomGroup()}-${randomGroup()}`)
}

/** Lowercases and drops spaces and dashes, so `K7MDQ X3PWE` and `k7mdq-x3pwe` both match. */
export function normalizeRecoveryCode(input: string): string {
    return input.toLowerCase().replace(/[\s-]/g, '')
}

export function isRecoveryCodeFormat(input: string): boolean {
    const normalized = normalizeRecoveryCode(input)
    return (
        normalized.length === GROUP_LENGTH * 2 && [...normalized].every((c) => ALPHABET.includes(c))
    )
}
