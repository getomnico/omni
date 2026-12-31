import { createHmac, randomBytes, timingSafeEqual } from 'crypto'
import { decodeBase32IgnorePadding, encodeBase32UpperCaseNoPadding } from '@oslojs/encoding'

// RFC 6238 defaults, which every authenticator app supports.
const PERIOD_SECONDS = 30
const DIGITS = 6
const SECRET_BYTES = 20
// Accept the previous and next step too, for clock drift between server and phone.
const DRIFT_STEPS = 1

export function generateTotpSecret(): string {
    return encodeBase32UpperCaseNoPadding(randomBytes(SECRET_BYTES))
}

export function totpStep(at: Date): number {
    return Math.floor(at.getTime() / 1000 / PERIOD_SECONDS)
}

export function totpCode(secret: string, step: number): string {
    const counter = Buffer.alloc(8)
    counter.writeBigUInt64BE(BigInt(step))
    const mac = createHmac('sha1', decodeBase32IgnorePadding(secret)).update(counter).digest()
    const offset = mac[mac.length - 1] & 0x0f
    const binary = mac.readUInt32BE(offset) & 0x7fffffff
    return (binary % 10 ** DIGITS).toString().padStart(DIGITS, '0')
}

export function isTotpCodeFormat(code: string): boolean {
    return new RegExp(`^\\d{${DIGITS}}$`).test(code)
}

/**
 * Returns the time step the code belongs to, or null when it matches none. A step at or before
 * `lastUsedStep` never matches, so a code that was already accepted can't be replayed.
 */
export function matchTotpCode(
    secret: string,
    code: string,
    at: Date,
    lastUsedStep: number | null,
): number | null {
    if (!isTotpCodeFormat(code)) return null
    const current = totpStep(at)
    for (let step = current - DRIFT_STEPS; step <= current + DRIFT_STEPS; step++) {
        if (lastUsedStep !== null && step <= lastUsedStep) continue
        const expected = Buffer.from(totpCode(secret, step))
        if (timingSafeEqual(expected, Buffer.from(code))) return step
    }
    return null
}

export function totpUri(secret: string, accountName: string, issuer: string): string {
    const label = `${encodeURIComponent(issuer)}:${encodeURIComponent(accountName)}`
    const params = new URLSearchParams({
        secret,
        issuer,
        algorithm: 'SHA1',
        digits: String(DIGITS),
        period: String(PERIOD_SECONDS),
    })
    return `otpauth://totp/${label}?${params.toString()}`
}
