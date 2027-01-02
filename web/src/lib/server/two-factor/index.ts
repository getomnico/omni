import { hash, verify } from '@node-rs/argon2'
import { twoFactorRepository } from '$lib/server/db/two-factor'
import { getTypedGlobal, setTypedGlobal } from '$lib/server/db/configuration'
import {
    invalidateOtherUserSessions,
    invalidateUserSessions,
    isLocalSignInMethod,
    sessionSignInMethod,
    type Session,
} from '$lib/server/auth'
import { revokeAllDesktopDevices } from '$lib/server/desktop'
import { matchTotpCode, isTotpCodeFormat } from './totp'
import {
    generateRecoveryCodes,
    isRecoveryCodeFormat,
    normalizeRecoveryCode,
} from './recovery-codes'

export interface TwoFactorStatus {
    totp: boolean
    passkeyCount: number
    recoveryCodesLeft: number
}

export type SecondFactorKind = 'totp' | 'recovery_code'

export function isTwoFactorOn(status: TwoFactorStatus): boolean {
    return status.totp || status.passkeyCount > 0
}

export async function getTwoFactorStatus(userId: string): Promise<TwoFactorStatus> {
    const [totp, passkeyCount, recoveryCodesLeft] = await Promise.all([
        twoFactorRepository.hasTotp(userId),
        twoFactorRepository.countPasskeys(userId),
        twoFactorRepository.countUnusedRecoveryCodes(userId),
    ])
    return { totp, passkeyCount, recoveryCodesLeft }
}

export async function hasSecondFactor(userId: string): Promise<boolean> {
    return isTwoFactorOn(await getTwoFactorStatus(userId))
}

/**
 * Whether a session may change the user's second factors. A password or magic-link session must
 * have passed one (or enrolled the first); SSO sessions are vouched for by the identity provider.
 */
export function sessionCanManageFactors(user: { authMethod: string }, session: Session): boolean {
    return session.secondFactor || !isLocalSignInMethod(sessionSignInMethod(user, session))
}

/**
 * Whether a session may add a factor. Anyone may add their first. After that it takes a session
 * that could manage factors, or a session that skipped the second step (an older one, or a stolen
 * cookie) could add its own authenticator or passkey and keep access.
 */
export async function sessionCanAddFactor(
    user: { id: string; authMethod: string },
    session: Session,
): Promise<boolean> {
    return sessionCanManageFactors(user, session) || !(await hasSecondFactor(user.id))
}

/**
 * Call after a factor is added. When it's the user's first, other sessions were opened without
 * a second step, so they're signed out, and so are desktop devices, which would get new ones.
 */
export async function afterFactorAdded(
    userId: string,
    session: Session,
    wasFirstFactor: boolean,
): Promise<void> {
    if (!wasFirstFactor) return
    await invalidateOtherUserSessions(userId, session.id)
    await revokeAllDesktopDevices(userId, session.deviceId)
}

async function hashRecoveryCode(code: string): Promise<string> {
    return hash(normalizeRecoveryCode(code))
}

/** Replaces the user's recovery codes and returns the new ones, to show once. */
export async function issueRecoveryCodes(userId: string): Promise<string[]> {
    const codes = generateRecoveryCodes()
    await twoFactorRepository.replaceRecoveryCodes(
        userId,
        await Promise.all(codes.map(hashRecoveryCode)),
    )
    return codes
}

export async function verifyTotp(userId: string, code: string): Promise<boolean> {
    const stored = await twoFactorRepository.getTotp(userId)
    if (!stored) return false
    const step = matchTotpCode(stored.secret, code, new Date(), stored.lastUsedStep)
    if (step === null) return false
    return twoFactorRepository.claimTotpStep(userId, step)
}

async function useRecoveryCode(userId: string, code: string): Promise<boolean> {
    const normalized = normalizeRecoveryCode(code)
    for (const stored of await twoFactorRepository.listUnusedRecoveryCodes(userId)) {
        if (await verify(stored.codeHash, normalized)) {
            return twoFactorRepository.markRecoveryCodeUsed(stored.id)
        }
    }
    return false
}

/** Checks a six-digit authenticator code or a recovery code. A recovery code works once. */
export async function verifySecondFactorCode(
    userId: string,
    code: string,
): Promise<SecondFactorKind | null> {
    const trimmed = code.trim()
    if (isTotpCodeFormat(trimmed.replace(/\s/g, ''))) {
        return (await verifyTotp(userId, trimmed.replace(/\s/g, ''))) ? 'totp' : null
    }
    if (isRecoveryCodeFormat(trimmed)) {
        return (await useRecoveryCode(userId, trimmed)) ? 'recovery_code' : null
    }
    return null
}

/**
 * Saves a confirmed authenticator. Returns recovery codes when this is the user's first second
 * factor, since they need a way back in if they lose the device.
 */
export async function enableTotp(userId: string, secret: string): Promise<string[] | null> {
    const hadSecondFactor = await hasSecondFactor(userId)
    await twoFactorRepository.saveTotp(userId, secret)
    return hadSecondFactor ? null : issueRecoveryCodes(userId)
}

async function dropRecoveryCodesIfNoFactorsLeft(userId: string): Promise<void> {
    if (!(await hasSecondFactor(userId))) {
        await twoFactorRepository.deleteRecoveryCodes(userId)
    }
}

export async function disableTotp(userId: string): Promise<void> {
    await twoFactorRepository.deleteTotp(userId)
    await dropRecoveryCodesIfNoFactorsLeft(userId)
}

export async function removePasskey(userId: string, passkeyId: string): Promise<boolean> {
    const removed = await twoFactorRepository.deletePasskey(userId, passkeyId)
    if (removed) await dropRecoveryCodesIfNoFactorsLeft(userId)
    return removed
}

/** For an admin helping someone who lost every factor: removes them all and signs them out. */
export async function resetTwoFactor(userId: string): Promise<void> {
    await twoFactorRepository.deleteAllForUser(userId)
    await invalidateUserSessions(userId)
    await revokeAllDesktopDevices(userId)
}

// The flag is read on every request from a local sign-in, so keep it briefly in memory.
const POLICY_CACHE_MS = 15_000
let policyCache: { required: boolean; readAt: number } | null = null

export async function isTwoFactorRequired(): Promise<boolean> {
    if (policyCache && Date.now() - policyCache.readAt < POLICY_CACHE_MS) {
        return policyCache.required
    }
    const value = await getTypedGlobal('require_two_factor')
    const required = value?.enabled ?? false
    policyCache = { required, readAt: Date.now() }
    return required
}

export async function setTwoFactorRequired(required: boolean): Promise<void> {
    await setTypedGlobal('require_two_factor', { enabled: required })
    policyCache = { required, readAt: Date.now() }
}
