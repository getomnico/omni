import { beforeEach, describe, expect, it, vi } from 'vitest'

const { store, sets, userRows } = vi.hoisted(() => ({
    store: new Map<string, string>(),
    sets: new Map<string, Set<string>>(),
    userRows: [] as { id: string; email: string; role: string; isActive: boolean }[],
}))

vi.mock('$lib/server/redis', () => ({
    getRedisClient: async () => ({
        setEx: async (key: string, _ttl: number, value: string) => void store.set(key, value),
        get: async (key: string) => store.get(key) ?? null,
        del: async (keys: string | string[]) => {
            for (const key of Array.isArray(keys) ? keys : [keys]) {
                store.delete(key)
                sets.delete(key)
            }
        },
        sAdd: async (key: string, member: string) => {
            sets.set(key, (sets.get(key) ?? new Set()).add(member))
        },
        sMembers: async (key: string) => [...(sets.get(key) ?? [])],
        expire: async () => true,
    }),
}))
vi.mock('$lib/server/db', () => ({
    db: { select: () => ({ from: () => ({ where: async () => userRows }) }) },
}))
vi.mock('./db/users.js', () => ({
    userRepository: { recordLogin: async () => {} },
}))
vi.mock('./db/userConfiguration.js', () => ({
    getUserConfiguration: async () => ({ memoryMode: null }),
}))

const { createSession, validateSessionToken, invalidateUserSessions } = await import('./auth')

describe('session ending', () => {
    beforeEach(() => {
        store.clear()
        sets.clear()
        userRows.length = 0
        userRows.push({ id: 'user-1', email: 'a@example.com', role: 'user', isActive: true })
    })

    it('ends every session of one user and leaves other users alone', async () => {
        await createSession('token-a1', 'user-1')
        await createSession('token-a2', 'user-1')
        await createSession('token-b', 'user-2')

        await invalidateUserSessions('user-1')

        expect((await validateSessionToken('token-a1')).session).toBeNull()
        expect((await validateSessionToken('token-a2')).session).toBeNull()
        expect(store.size).toBe(1)
    })

    it('rejects and removes a session whose user is inactive, even without an index entry', async () => {
        await createSession('token-a1', 'user-1')
        sets.clear()
        userRows[0].isActive = false

        const result = await validateSessionToken('token-a1')

        expect(result).toEqual({ session: null, user: null })
        expect(store.size).toBe(0)
    })

    it('still accepts a session for an active user', async () => {
        await createSession('token-a1', 'user-1')

        const result = await validateSessionToken('token-a1')

        expect(result.user?.id).toBe('user-1')
    })
})
