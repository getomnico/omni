import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import { ulid } from 'ulid'
import { getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'

vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/google-dwd', () => ({
    isGoogleSourceType: vi.fn(),
    requireGoogleDwd: vi.fn(),
}))
vi.mock('$lib/server/limits.js', () => ({ enforceLimit: vi.fn(), LIMITS: {} }))
vi.mock('$lib/server/db/connectors', () => ({ getSourceTypeOwner: vi.fn() }))
vi.mock('$lib/server/extensions/admin-events', () => ({ emitSourceEvent: vi.fn() }))

const { GET } = await import('../../../routes/api/sources/+server')
const { GET: GET_V1 } = await import('../../../routes/api/v1/sources/+server')

const alice = { id: ulid(), role: 'user' }
const bob = { id: ulid(), role: 'user' }
const admin = { id: ulid(), role: 'admin' }

beforeAll(async () => {
    const db = await startTestDb()
    await db.insert(schema.user).values(
        [alice, bob, admin].map((u) => ({
            ...u,
            email: `${u.id}@example.com`,
            passwordHash: 'x',
            isActive: true,
        })),
    )
    await db.insert(schema.sources).values(
        [
            { name: 'shared', scope: 'org', createdBy: admin.id },
            { name: 'alice', scope: 'user', createdBy: alice.id },
            { name: 'bob', scope: 'user', createdBy: bob.id },
            { name: 'deleted', scope: 'org', createdBy: admin.id, isDeleted: true },
        ].map((s) => ({ id: ulid(), sourceType: 'web', config: { root_url: s.name }, ...s })),
    )
}, 120_000)
afterAll(stopTestDb)

async function list(user: { id: string; role: string }) {
    const event = { locals: { user, apiKeyAllowedSources: null } } as never
    const sources: { name: string; config: { root_url?: string } }[] = await (
        await GET(event)
    ).json()
    const v1: { sources: { name: string }[] } = await (await GET_V1(event)).json()
    expect(v1.sources.map((s) => s.name).sort()).toEqual(sources.map((s) => s.name).sort())
    return sources.map((s) => (s.config.root_url ? `${s.name} with settings` : s.name)).sort()
}

it('lists shared sources and your own, and shows settings only to the owner', async () => {
    expect(await list(alice)).toEqual(['alice with settings', 'shared'])
})

it('lists everything for an admin', async () => {
    expect(await list(admin)).toEqual([
        'alice with settings',
        'bob with settings',
        'shared with settings',
    ])
})
