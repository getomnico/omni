import { sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { db } from '$lib/server/db'
import type * as table from '$lib/server/db/schema'
import { userRepository } from '$lib/server/db/users'
import { DomainService } from '$lib/server/domains'
import { invalidateUserSessions } from '$lib/server/auth'
import { revokeAllDesktopDevices } from '$lib/server/desktop'
import {
    emitEvent,
    userActor,
    type Actor,
    type RequestInfo,
    type UserCreationMethod,
    type UserProfileField,
} from '$lib/server/extensions/events'

export type UserRole = 'admin' | 'user' | 'viewer'
export type UserAuthMethod = 'password' | 'magic_link' | 'both'
export type UserRecord = typeof table.user.$inferSelect

export class UserNotFoundError extends Error {
    constructor(userId: string) {
        super(`User not found: ${userId}`)
        this.name = 'UserNotFoundError'
    }
}

export class UserEmailTakenError extends Error {
    constructor(email: string) {
        super(`A user with this email already exists: ${email}`)
        this.name = 'UserEmailTakenError'
    }
}

const POSTGRES_UNIQUE_VIOLATION = '23505'

function hasUniqueViolationCode(error: unknown): boolean {
    return (
        typeof error === 'object' &&
        error !== null &&
        'code' in error &&
        error.code === POSTGRES_UNIQUE_VIOLATION
    )
}

// Drizzle wraps driver errors, so the Postgres code is on `cause` rather than the error itself.
function isUniqueViolation(error: unknown): boolean {
    if (hasUniqueViolationCode(error)) return true
    return error instanceof Error && hasUniqueViolationCode(error.cause)
}

export interface CreateUserInput {
    email: string
    fullName?: string | null
    role: UserRole
    method: UserCreationMethod
    authMethod?: UserAuthMethod
    passwordHash?: string | null
    mustChangePassword?: boolean
    /** Who is creating the user. Defaults to the new user, for self sign-up and SSO. */
    actor?: Actor
    request: RequestInfo
}

/** Inserts a user and emits `user.created`. Throws `UserEmailTakenError` if the email is in use. */
export async function createUser(input: CreateUserInput): Promise<UserRecord> {
    const email = input.email.toLowerCase()
    const id = ulid()

    let created: UserRecord
    try {
        created = await userRepository.create({
            id,
            email,
            fullName: input.fullName,
            passwordHash: input.passwordHash,
            role: input.role,
            authMethod: input.authMethod,
            domain: DomainService.extractDomainFromEmail(email),
            isActive: true,
            mustChangePassword: input.mustChangePassword,
            createdAt: new Date(),
        })
    } catch (error) {
        if (isUniqueViolation(error)) throw new UserEmailTakenError(email)
        throw error
    }

    await emitEvent('user.created', {
        actor: input.actor ?? userActor({ id, email }),
        occurredAt: new Date(),
        ...input.request,
        userId: id,
        email,
        role: input.role,
        method: input.method,
    })
    return created
}

const FIRST_ADMIN_LOCK_KEY = 7402

/**
 * Creates the first admin, or returns null when there already is one or another request is
 * creating it. The lock keeps two sign-ups at the same moment from both becoming admins. It never
 * waits, because the insert needs a second connection from the pool.
 */
export async function createFirstAdmin(
    input: Omit<CreateUserInput, 'role'>,
): Promise<UserRecord | null> {
    return await db.transaction(async (tx) => {
        const [lock] = await tx.execute<{ locked: boolean }>(
            sql`SELECT pg_try_advisory_xact_lock(${FIRST_ADMIN_LOCK_KEY}) AS locked`,
        )
        if (!lock?.locked || (await userRepository.hasAnyAdminUsers())) return null
        return await createUser({ ...input, role: 'admin' })
    })
}

export interface UpdateUserProfileInput {
    userId: string
    fullName?: string | null
    email?: string
    actor: Actor
    request: RequestInfo
}

/**
 * Changes a user's name and email and emits `user.profileChanged` for the fields that actually
 * changed. Fields left undefined are not touched. If nothing changes, nothing is written and no
 * event is emitted. Throws `UserNotFoundError` or `UserEmailTakenError`.
 */
export async function updateUserProfile(input: UpdateUserProfileInput): Promise<UserRecord> {
    const existing = await userRepository.findById(input.userId)
    if (!existing) throw new UserNotFoundError(input.userId)

    const changes: Partial<typeof table.user.$inferInsert> = {}
    const changedFields: UserProfileField[] = []

    if (input.fullName !== undefined && input.fullName !== existing.fullName) {
        changes.fullName = input.fullName
        changedFields.push('fullName')
    }
    if (input.email !== undefined) {
        const email = input.email.toLowerCase()
        if (email !== existing.email) {
            changes.email = email
            changes.domain = DomainService.extractDomainFromEmail(email)
            changedFields.push('email')
        }
    }

    if (changedFields.length === 0) return existing

    let updated: UserRecord
    try {
        updated = await userRepository.update(input.userId, { ...changes, updatedAt: new Date() })
    } catch (error) {
        if (isUniqueViolation(error) && changes.email) throw new UserEmailTakenError(changes.email)
        throw error
    }

    await emitEvent('user.profileChanged', {
        actor: input.actor,
        occurredAt: new Date(),
        ...input.request,
        userId: existing.id,
        previousEmail: existing.email,
        email: changes.email ?? existing.email,
        changedFields,
    })
    return updated
}

export interface SetUserActiveInput {
    userId: string
    isActive: boolean
    /** The admin who does this in the app. Checks that an active admin remains. */
    adminId?: string
    actor: Actor
    request: RequestInfo
}

/**
 * Activates or deactivates a user and emits `user.activeChanged`. Deactivating also ends the
 * user's sessions; their API keys stop working because key validation checks the user.
 * Setting the state a user already has changes nothing and emits no event.
 * Throws `UserNotFoundError`, and `AdminRequiredError` when `adminId` is given.
 */
export async function setUserActive(input: SetUserActiveInput): Promise<UserRecord> {
    const existing = await userRepository.findById(input.userId)
    if (!existing) throw new UserNotFoundError(input.userId)
    if (existing.isActive === input.isActive) return existing

    const updated = input.adminId
        ? await userRepository.updateAsAdmin(input.adminId, input.userId, {
              isActive: input.isActive,
          })
        : await userRepository.update(input.userId, {
              isActive: input.isActive,
              updatedAt: new Date(),
          })

    if (!input.isActive) {
        await invalidateUserSessions(input.userId)
        await revokeAllDesktopDevices(input.userId)
    }

    await emitEvent('user.activeChanged', {
        actor: input.actor,
        occurredAt: new Date(),
        ...input.request,
        userId: existing.id,
        email: existing.email,
        isActive: input.isActive,
    })
    return updated
}
