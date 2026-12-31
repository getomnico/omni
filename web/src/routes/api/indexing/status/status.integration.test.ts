// Opens many status streams against Postgres and counts the connections they use.
import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import { sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import {
    createTestUser,
    getTestDb,
    getTestDbUrl,
    startTestDb,
    stopTestDb,
} from '$lib/server/db/test-setup'

vi.mock('$lib/server/db/index.js', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/config.js', () => ({ constructDatabaseUrl: () => getTestDbUrl() }))

import { GET } from './+server.js'

const STREAMS = 40
const sourceId = ulid()
let userId: string

beforeAll(async () => {
    const db = await startTestDb()
    userId = await createTestUser(db)
    await db.execute(sql`
        INSERT INTO sources (id, name, source_type, config, created_by, scope)
        VALUES (${sourceId}, 'Mine', 'web', '{}', ${userId}, 'user')`)
}, 120_000)

afterAll(async () => {
    process.emit('SIGTERM')
    await stopTestDb()
})

async function openStream() {
    const event = {
        url: new URL('http://omni.test/api/indexing/status'),
        locals: { user: { id: userId, role: 'user' } },
    } as unknown as Parameters<typeof GET>[0]
    const response = await GET(event)
    const reader = response.body!.getReader()
    const next = async () => new TextDecoder().decode((await reader.read()).value)
    await next()
    return { next, close: () => reader.cancel() }
}

async function listenerPids(): Promise<number[]> {
    const rows = await getTestDb().execute(
        sql`SELECT pid FROM pg_stat_activity
            WHERE datname = current_database() AND query ILIKE 'listen%'`,
    )
    return rows.map((row) => Number(row.pid))
}

async function addSyncRun() {
    await getTestDb().execute(sql`
        INSERT INTO sync_runs (id, source_id, sync_type, status, started_at)
        VALUES (${ulid()}, ${sourceId}, 'full', 'completed', now())`)
}

it('serves every stream over one connection, also after that connection is lost', async () => {
    const streams = await Promise.all(Array.from({ length: STREAMS }, openStream))
    await vi.waitFor(async () => expect(await listenerPids()).toHaveLength(1))

    const updates = streams.map((stream) => stream.next())
    await addSyncRun()
    for (const update of await Promise.all(updates)) expect(update).toContain('"completed"')

    const [pid] = await listenerPids()
    await getTestDb().execute(sql`SELECT pg_terminate_backend(${pid})`)
    await vi.waitFor(
        async () => {
            const pids = await listenerPids()
            expect(pids).toHaveLength(1)
            expect(pids[0]).not.toBe(pid)
        },
        { timeout: 20_000, interval: 200 },
    )
    // Updates less than a second apart are dropped.
    await new Promise((resolve) => setTimeout(resolve, 1100))
    const later = streams.map((stream) => stream.next())
    await addSyncRun()
    for (const update of await Promise.all(later)) expect(update).toContain('"completed"')

    await Promise.all(streams.map((stream) => stream.close()))
}, 60_000)
