import { describe, it, expect, beforeAll, afterAll } from 'vitest'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { startTestDb, stopTestDb, createTestUser } from './test-setup'
import { UserRepository } from './users'
import * as schema from './schema'

let db: PostgresJsDatabase<typeof schema>
let repo: UserRepository

beforeAll(async () => {
    db = await startTestDb()
    repo = new UserRepository(db)
}, 120_000)

afterAll(async () => {
    await stopTestDb()
})

const MINUTE = 60_000

describe('UserRepository activity', () => {
    it('records the first activity and skips writes inside the interval', async () => {
        const userId = await createTestUser(db)
        const first = new Date('2026-03-01T10:00:00Z')

        await repo.recordActivity(userId, first, 5 * MINUTE)
        expect((await repo.findById(userId))?.lastActiveAt).toEqual(first)

        await repo.recordActivity(userId, new Date(first.getTime() + 2 * MINUTE), 5 * MINUTE)
        expect((await repo.findById(userId))?.lastActiveAt).toEqual(first)

        const later = new Date(first.getTime() + 6 * MINUTE)
        await repo.recordActivity(userId, later, 5 * MINUTE)
        expect((await repo.findById(userId))?.lastActiveAt).toEqual(later)
    })

    it('records a login as both last login and last activity', async () => {
        const userId = await createTestUser(db)
        const at = new Date('2026-03-02T09:30:00Z')

        await repo.recordLogin(userId, at)

        const found = await repo.findById(userId)
        expect(found?.lastLoginAt).toEqual(at)
        expect(found?.lastActiveAt).toEqual(at)
    })

    it('leaves updatedAt alone when recording activity or a login', async () => {
        const userId = await createTestUser(db)
        const before = (await repo.findById(userId))!.updatedAt

        await repo.recordActivity(userId, new Date(), 5 * MINUTE)
        await repo.recordLogin(userId, new Date())
        expect((await repo.findById(userId))?.updatedAt).toEqual(before)

        await repo.update(userId, { fullName: 'Renamed' })
        expect((await repo.findById(userId))!.updatedAt.getTime()).toBeGreaterThan(before.getTime())
    })
})
