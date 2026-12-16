import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { SessionDetails } from './auth'

const { store, sets, userRows } = vi.hoisted(() => ({
    store: new Map<string, string>(),
    sets: new Map<string, Set<string>>(),
    userRows: [] as { id: string; email: string; role: string; isActive: boolean }[],
}))

vi.mock('$lib/server/redis', () => ({
    getRedisClient: async () => ({
        setEx: async (key: string, _ttl: number, value: string) => void store.set(key, value),
        get: async (key: string) => store.get(key) ?? null,
        set: async (key: string, value: string, options?: { condition?: 'NX' | 'XX' }) => {
            if (options?.condition === 'XX' && !store.has(key)) return null
            if (options?.condition === 'NX' && store.has(key)) return null
            store.set(key, value)
            return 'OK'
        },
        exists: async (key: string) => (store.has(key) ? 1 : 0),
        mGet: async (keys: string[]) => keys.map((key) => store.get(key) ?? null),
        sRem: async (key: string, members: string | string[]) => {
            for (const member of Array.isArray(members) ? members : [members]) {
                sets.get(key)?.delete(member)
            }
        },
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

const {
    createSession,
    validateSessionToken,
    invalidateUserSessions,
    invalidateOtherUserSessions,
    listUserSessions,
    markSessionSecondFactor,
    revokeUserSession,
    sessionIdFromToken,
} = await import('./auth')

const details = (overrides: Partial<SessionDetails> = {}): SessionDetails => ({
    method: 'password',
    secondFactor: false,
    userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131.0 Safari/537.36',
    ip: '203.0.113.7',
    ...overrides,
})

describe('session ending', () => {
    beforeEach(() => {
        store.clear()
        sets.clear()
        userRows.length = 0
        userRows.push({ id: 'user-1', email: 'a@example.com', role: 'user', isActive: true })
    })

    it('ends every session of one user and leaves other users alone', async () => {
        await createSession('token-a1', 'user-1', details())
        await createSession('token-a2', 'user-1', details())
        await createSession('token-b', 'user-2', details())

        await invalidateUserSessions('user-1')

        expect((await validateSessionToken('token-a1')).session).toBeNull()
        expect((await validateSessionToken('token-a2')).session).toBeNull()
        expect([...store.keys()].filter((key) => key.startsWith('session:'))).toHaveLength(1)
    })

    it('rejects and removes a session whose user is inactive, even without an index entry', async () => {
        await createSession('token-a1', 'user-1', details())
        sets.clear()
        userRows[0].isActive = false

        const result = await validateSessionToken('token-a1')

        expect(result).toEqual({ session: null, user: null })
        expect(store.size).toBe(0)
    })

    it('still accepts a session for an active user', async () => {
        await createSession('token-a1', 'user-1', details())

        const result = await validateSessionToken('token-a1')

        expect(result.user?.id).toBe('user-1')
    })
})

describe('session list', () => {
    beforeEach(() => {
        store.clear()
        sets.clear()
        userRows.length = 0
        userRows.push({ id: 'user-1', email: 'a@example.com', role: 'user', isActive: true })
    })

    it('lists the user sessions with how and where they signed in', async () => {
        await createSession('token-a1', 'user-1', details())
        await createSession('token-a2', 'user-1', details({ method: 'google', ip: '198.51.100.2' }))
        await createSession('token-b', 'user-2', details())

        const sessions = await listUserSessions('user-1')

        expect(sessions.map((s) => s.method).sort()).toEqual(['google', 'password'])
        expect(sessions.find((s) => s.method === 'google')?.ip).toBe('198.51.100.2')
    })

    it('drops index entries whose session is gone', async () => {
        await createSession('token-a1', 'user-1', details())
        await createSession('token-a2', 'user-1', details())
        store.delete(`session:${sessionIdFromToken('token-a2')}`)

        const sessions = await listUserSessions('user-1')

        expect(sessions).toHaveLength(1)
        expect(sets.get('user-sessions:user-1')?.size).toBe(1)
    })

    it('signs out the other sessions and keeps the current one', async () => {
        await createSession('token-a1', 'user-1', details())
        await createSession('token-a2', 'user-1', details())
        await createSession('token-a3', 'user-1', details())

        const ended = await invalidateOtherUserSessions('user-1', sessionIdFromToken('token-a1'))

        expect(ended).toBe(2)
        expect((await validateSessionToken('token-a1')).session).not.toBeNull()
        expect((await validateSessionToken('token-a2')).session).toBeNull()
    })

    it("won't revoke another user's session", async () => {
        await createSession('token-b', 'user-2', details())

        expect(await revokeUserSession('user-1', sessionIdFromToken('token-b'))).toBe(false)
        expect(store.has(`session:${sessionIdFromToken('token-b')}`)).toBe(true)
    })

    it('records a second factor on an existing session', async () => {
        await createSession('token-a1', 'user-1', details())

        await markSessionSecondFactor(sessionIdFromToken('token-a1'))

        expect((await validateSessionToken('token-a1')).session?.secondFactor).toBe(true)
    })

    it('still reads sessions stored before sign-in details were recorded', async () => {
        const id = sessionIdFromToken('legacy')
        store.set(
            `session:${id}`,
            JSON.stringify({ id, userId: 'user-1', expiresAt: new Date(Date.now() + 60_000) }),
        )

        const { session } = await validateSessionToken('legacy')

        expect(session?.method).toBeNull()
        expect(session?.secondFactor).toBe(false)
        expect(await listUserSessions('user-1')).toHaveLength(1)
    })

    it('refuses an older unlisted session once the user signs out everywhere', async () => {
        const id = sessionIdFromToken('legacy')
        store.set(
            `session:${id}`,
            JSON.stringify({ id, userId: 'user-1', expiresAt: new Date(Date.now() + 60_000) }),
        )

        await invalidateUserSessions('user-1')

        expect((await validateSessionToken('legacy')).session).toBeNull()
        expect(store.has(`session:${id}`)).toBe(false)
    })

    it("doesn't bring back a session that ended while it was being used", async () => {
        await createSession('token-a1', 'user-1', details())
        const id = sessionIdFromToken('token-a1')
        await markSessionSecondFactor(id)
        store.delete(`session:${id}`)

        await markSessionSecondFactor(id)

        expect(store.has(`session:${id}`)).toBe(false)
    })
})
