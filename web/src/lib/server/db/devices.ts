import { and, desc, eq, isNull, lt, ne } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { ulid } from 'ulid'
import { db } from './index'
import { devices, user } from './schema'
import * as schema from './schema'
import type { Device } from './schema'

export const DESKTOP_PLATFORMS = ['macos', 'windows', 'linux'] as const
export type DesktopPlatform = (typeof DESKTOP_PLATFORMS)[number]

export function isDesktopPlatform(value: string): value is DesktopPlatform {
    return (DESKTOP_PLATFORMS as readonly string[]).includes(value)
}

export interface DeviceSummary {
    id: string
    name: string
    platform: DesktopPlatform
    createdAt: Date
    lastSeenAt: Date
}

export interface DeviceOwner {
    deviceId: string
    user: Pick<
        typeof user.$inferSelect,
        'id' | 'email' | 'role' | 'isActive' | 'mustChangePassword' | 'authMethod'
    >
}

function toSummary(row: Device): DeviceSummary {
    if (!isDesktopPlatform(row.platform)) {
        throw new Error(`Device ${row.id} has unknown platform ${row.platform}`)
    }
    return {
        id: row.id,
        name: row.name,
        platform: row.platform,
        createdAt: row.createdAt,
        lastSeenAt: row.lastSeenAt,
    }
}

export class DeviceRepository {
    private db: PostgresJsDatabase<typeof schema>

    constructor(dbInstance: PostgresJsDatabase<typeof schema> = db) {
        this.db = dbInstance
    }

    async create(
        userId: string,
        name: string,
        platform: DesktopPlatform,
        tokenHash: string,
    ): Promise<DeviceSummary> {
        const [row] = await this.db
            .insert(devices)
            .values({ id: ulid(), userId, name, platform, tokenHash })
            .returning()
        return toSummary(row)
    }

    /** Finds the owner of an unrevoked device token, whether or not the user is active. */
    async findOwnerByTokenHash(tokenHash: string): Promise<DeviceOwner | null> {
        const [row] = await this.db
            .select({
                deviceId: devices.id,
                user: {
                    id: user.id,
                    email: user.email,
                    role: user.role,
                    isActive: user.isActive,
                    mustChangePassword: user.mustChangePassword,
                    authMethod: user.authMethod,
                },
            })
            .from(devices)
            .innerJoin(user, eq(devices.userId, user.id))
            .where(and(eq(devices.tokenHash, tokenHash), isNull(devices.revokedAt)))
            .limit(1)
        return row ?? null
    }

    async isRevoked(deviceId: string): Promise<boolean> {
        const [row] = await this.db
            .select({ revokedAt: devices.revokedAt })
            .from(devices)
            .where(eq(devices.id, deviceId))
        return !row || row.revokedAt !== null
    }

    async listActiveForUser(userId: string): Promise<DeviceSummary[]> {
        const rows = await this.db
            .select()
            .from(devices)
            .where(and(eq(devices.userId, userId), isNull(devices.revokedAt)))
            .orderBy(desc(devices.lastSeenAt))
        return rows.map(toSummary)
    }

    async recordSeen(deviceId: string, at: Date, minIntervalMs: number): Promise<void> {
        const staleBefore = new Date(at.getTime() - minIntervalMs)
        await this.db
            .update(devices)
            .set({ lastSeenAt: at })
            .where(and(eq(devices.id, deviceId), lt(devices.lastSeenAt, staleBefore)))
    }

    /** Returns the ids of the devices it revoked. */
    async revokeAllForUser(
        userId: string,
        exceptDeviceId: string | null = null,
    ): Promise<string[]> {
        const rows = await this.db
            .update(devices)
            .set({ revokedAt: new Date() })
            .where(
                and(
                    eq(devices.userId, userId),
                    isNull(devices.revokedAt),
                    exceptDeviceId === null ? undefined : ne(devices.id, exceptDeviceId),
                ),
            )
            .returning({ id: devices.id })
        return rows.map((row) => row.id)
    }

    /** Returns false when the device is not the user's or was already revoked. */
    async revoke(deviceId: string, userId: string): Promise<boolean> {
        const rows = await this.db
            .update(devices)
            .set({ revokedAt: new Date() })
            .where(
                and(
                    eq(devices.id, deviceId),
                    eq(devices.userId, userId),
                    isNull(devices.revokedAt),
                ),
            )
            .returning({ id: devices.id })
        return rows.length > 0
    }
}

export const deviceRepository = new DeviceRepository()
