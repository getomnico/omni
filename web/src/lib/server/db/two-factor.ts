import { and, asc, eq, isNull, lt, or, sql } from 'drizzle-orm'
import { createId } from '@paralleldrive/cuid2'
import { db } from './index'
import { userPasskeys, userRecoveryCodes, userTotp, type UserPasskey } from './schema'
import { decrypt, encrypt, type EncryptedData } from '$lib/server/crypto/encryption'

export interface StoredTotp {
    secret: string
    lastUsedStep: number | null
}

export interface StoredRecoveryCode {
    id: string
    codeHash: string
}

function parseEncryptedData(value: unknown): EncryptedData {
    const record = value as Partial<EncryptedData> | null
    if (
        !record ||
        typeof record.data !== 'string' ||
        typeof record.nonce !== 'string' ||
        typeof record.salt !== 'string'
    ) {
        throw new Error('user_totp.secret is not encrypted data')
    }
    return { data: record.data, nonce: record.nonce, salt: record.salt }
}

export const twoFactorRepository = {
    async getTotp(userId: string): Promise<StoredTotp | null> {
        const [row] = await db.select().from(userTotp).where(eq(userTotp.userId, userId)).limit(1)
        if (!row) return null
        return {
            secret: decrypt(parseEncryptedData(row.secret)),
            lastUsedStep: row.lastUsedStep,
        }
    },

    async hasTotp(userId: string): Promise<boolean> {
        const [row] = await db
            .select({ userId: userTotp.userId })
            .from(userTotp)
            .where(eq(userTotp.userId, userId))
            .limit(1)
        return row !== undefined
    },

    async saveTotp(userId: string, secret: string): Promise<void> {
        const encrypted = encrypt(secret)
        await db
            .insert(userTotp)
            .values({ userId, secret: encrypted, lastUsedStep: null })
            .onConflictDoUpdate({
                target: userTotp.userId,
                set: { secret: encrypted, lastUsedStep: null, createdAt: new Date() },
            })
    },

    /**
     * Claims a time step for the user's authenticator. Returns false when this step (or a later
     * one) was already used, so two requests racing with the same code can't both succeed.
     */
    async claimTotpStep(userId: string, step: number): Promise<boolean> {
        const updated = await db
            .update(userTotp)
            .set({ lastUsedStep: step })
            .where(
                and(
                    eq(userTotp.userId, userId),
                    or(isNull(userTotp.lastUsedStep), lt(userTotp.lastUsedStep, step)),
                ),
            )
            .returning({ userId: userTotp.userId })
        return updated.length > 0
    },

    async deleteTotp(userId: string): Promise<void> {
        await db.delete(userTotp).where(eq(userTotp.userId, userId))
    },

    async replaceRecoveryCodes(userId: string, codeHashes: string[]): Promise<void> {
        await db.transaction(async (tx) => {
            await tx.delete(userRecoveryCodes).where(eq(userRecoveryCodes.userId, userId))
            await tx
                .insert(userRecoveryCodes)
                .values(codeHashes.map((codeHash) => ({ id: createId(), userId, codeHash })))
        })
    },

    async listUnusedRecoveryCodes(userId: string): Promise<StoredRecoveryCode[]> {
        return db
            .select({ id: userRecoveryCodes.id, codeHash: userRecoveryCodes.codeHash })
            .from(userRecoveryCodes)
            .where(and(eq(userRecoveryCodes.userId, userId), isNull(userRecoveryCodes.usedAt)))
    },

    async countUnusedRecoveryCodes(userId: string): Promise<number> {
        const [row] = await db
            .select({ count: sql<number>`count(*)::int` })
            .from(userRecoveryCodes)
            .where(and(eq(userRecoveryCodes.userId, userId), isNull(userRecoveryCodes.usedAt)))
        return row.count
    },

    /** Marks a code used. Returns false if it was used already, by a concurrent request say. */
    async markRecoveryCodeUsed(id: string): Promise<boolean> {
        const updated = await db
            .update(userRecoveryCodes)
            .set({ usedAt: new Date() })
            .where(and(eq(userRecoveryCodes.id, id), isNull(userRecoveryCodes.usedAt)))
            .returning({ id: userRecoveryCodes.id })
        return updated.length > 0
    },

    async deleteRecoveryCodes(userId: string): Promise<void> {
        await db.delete(userRecoveryCodes).where(eq(userRecoveryCodes.userId, userId))
    },

    async listPasskeys(userId: string): Promise<UserPasskey[]> {
        return db
            .select()
            .from(userPasskeys)
            .where(eq(userPasskeys.userId, userId))
            .orderBy(asc(userPasskeys.createdAt))
    },

    async countPasskeys(userId: string): Promise<number> {
        const [row] = await db
            .select({ count: sql<number>`count(*)::int` })
            .from(userPasskeys)
            .where(eq(userPasskeys.userId, userId))
        return row.count
    },

    async findPasskey(id: string): Promise<UserPasskey | null> {
        const [row] = await db.select().from(userPasskeys).where(eq(userPasskeys.id, id)).limit(1)
        return row ?? null
    },

    async insertPasskey(passkey: {
        id: string
        userId: string
        name: string
        publicKey: string
        counter: number
        transports: string[]
    }): Promise<void> {
        await db.insert(userPasskeys).values(passkey)
    },

    async recordPasskeyUse(id: string, counter: number): Promise<void> {
        await db
            .update(userPasskeys)
            .set({ counter, lastUsedAt: new Date() })
            .where(eq(userPasskeys.id, id))
    },

    async deletePasskey(userId: string, id: string): Promise<boolean> {
        const deleted = await db
            .delete(userPasskeys)
            .where(and(eq(userPasskeys.id, id), eq(userPasskeys.userId, userId)))
            .returning({ id: userPasskeys.id })
        return deleted.length > 0
    },

    /** IDs of the users who have an authenticator app or a passkey. */
    async listUserIdsWithSecondFactor(): Promise<Set<string>> {
        const [totpRows, passkeyRows] = await Promise.all([
            db.select({ userId: userTotp.userId }).from(userTotp),
            db.selectDistinct({ userId: userPasskeys.userId }).from(userPasskeys),
        ])
        return new Set([...totpRows, ...passkeyRows].map((row) => row.userId))
    },

    async deleteAllForUser(userId: string): Promise<void> {
        await db.transaction(async (tx) => {
            await tx.delete(userTotp).where(eq(userTotp.userId, userId))
            await tx.delete(userRecoveryCodes).where(eq(userRecoveryCodes.userId, userId))
            await tx.delete(userPasskeys).where(eq(userPasskeys.userId, userId))
        })
    },
}
