import { and, count, eq, isNull, lt, or } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { db } from './index'
import { user } from './schema'
import * as schema from './schema'

type Transaction = Parameters<Parameters<PostgresJsDatabase<typeof schema>['transaction']>[0]>[0]

/**
 * Keeps the active admins as they are until the transaction ends, so that two admins who act at
 * the same moment can't remove each other.
 */
export async function lockActiveAdmins(tx: Transaction): Promise<Set<string>> {
    const admins = await tx
        .select({ id: user.id })
        .from(user)
        .where(and(eq(user.role, 'admin'), eq(user.isActive, true)))
        .orderBy(user.id)
        .for('update')
    return new Set(admins.map((admin) => admin.id))
}

export class AdminRequiredError extends Error {}

export class UserRepository {
    private db: PostgresJsDatabase<typeof schema>

    constructor(dbInstance: PostgresJsDatabase<typeof schema> = db) {
        this.db = dbInstance
    }

    /**
     * Check if any users exist in the system (lightweight check)
     */
    async hasAnyUsers(): Promise<boolean> {
        const [firstUser] = await this.db.select({ id: user.id }).from(user).limit(1)

        return !!firstUser
    }

    /**
     * Check if any admin users exist in the system (lightweight check)
     */
    async hasAnyAdminUsers(): Promise<boolean> {
        const [firstAdmin] = await this.db
            .select({ id: user.id })
            .from(user)
            .where(eq(user.role, 'admin'))
            .limit(1)

        return !!firstAdmin
    }

    /**
     * Get total count of users
     */
    async getUserCount(): Promise<number> {
        const [result] = await this.db.select({ count: count() }).from(user)
        return result.count
    }

    /**
     * Find user by email
     */
    async findByEmail(email: string) {
        const [foundUser] = await this.db
            .select()
            .from(user)
            .where(eq(user.email, email.toLowerCase()))

        return foundUser
    }

    /**
     * Find user by ID
     */
    async findById(id: string) {
        const [foundUser] = await this.db.select().from(user).where(eq(user.id, id))

        return foundUser
    }

    /**
     * Create a new user
     */
    async create(userData: typeof user.$inferInsert) {
        const [newUser] = await this.db.insert(user).values(userData).returning()

        return newUser
    }

    /**
     * Update a user's role or active state on behalf of an admin. Throws `AdminRequiredError`
     * when that would leave no active admin, or when the admin isn't one anymore.
     */
    async updateAsAdmin(
        adminId: string,
        id: string,
        changes: Partial<Pick<typeof user.$inferInsert, 'role' | 'isActive'>>,
    ) {
        return await this.db.transaction(async (tx) => {
            const admins = await lockActiveAdmins(tx)
            if (!admins.has(adminId)) throw new AdminRequiredError('You are no longer an admin')
            admins.delete(id)
            if (admins.size === 0)
                throw new AdminRequiredError('There must be another active admin')
            const [updated] = await tx
                .update(user)
                .set({ ...changes, updatedAt: new Date() })
                .where(eq(user.id, id))
                .returning()
            return updated
        })
    }

    /**
     * Update user by ID
     */
    async update(id: string, userData: Partial<typeof user.$inferInsert>) {
        const [updatedUser] = await this.db
            .update(user)
            .set(userData)
            .where(eq(user.id, id))
            .returning()

        return updatedUser
    }

    async recordLogin(id: string, at: Date): Promise<void> {
        await this.db.update(user).set({ lastLoginAt: at, lastActiveAt: at }).where(eq(user.id, id))
    }

    /**
     * The guard on the old value keeps several web replicas from each writing the same
     * user within one interval.
     */
    async recordActivity(id: string, at: Date, minIntervalMs: number): Promise<void> {
        const staleBefore = new Date(at.getTime() - minIntervalMs)
        await this.db
            .update(user)
            .set({ lastActiveAt: at })
            .where(
                and(
                    eq(user.id, id),
                    or(isNull(user.lastActiveAt), lt(user.lastActiveAt, staleBefore)),
                ),
            )
    }

    /**
     * Check if email exists
     */
    async emailExists(email: string): Promise<boolean> {
        const [existingUser] = await this.db
            .select({ id: user.id })
            .from(user)
            .where(eq(user.email, email.toLowerCase()))
            .limit(1)

        return !!existingUser
    }
}

// Export a default instance for convenience
export const userRepository = new UserRepository()
