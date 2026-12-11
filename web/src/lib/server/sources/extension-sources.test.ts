import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { and, eq } from 'drizzle-orm'
import { ulid } from 'ulid'
import { createTestUser, getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'

vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/config', () => ({
    getConfig: () => ({ services: { connectorManagerUrl: 'http://cm.test' } }),
}))

const {
    createExtensionSource,
    deleteExtensionSource,
    emitPersonDeleted,
    emitPersonSync,
    ExtensionSourceNotFoundError,
} = await import('./extension-sources')
const { userActor, systemActor } = await import('$lib/server/extensions/events')

interface EmittedEvent {
    sync_run_id: string
    source_id: string
    event: { type: string; sync_run_id: string }
}

let emitted: EmittedEvent[]
let createCalls: number

// Stands in for the connector manager's /sdk/sync/create and /sdk/events,
// enforcing the same rules: one running run per source, and events only into
// a running run.
async function fakeConnectorManager(input: string | URL | Request, init?: RequestInit) {
    const db = getTestDb()
    const url = String(input)
    const body = JSON.parse(String(init?.body))
    if (url === 'http://cm.test/sdk/sync/create') {
        createCalls += 1
        const running = await db
            .select()
            .from(schema.syncRuns)
            .where(
                and(
                    eq(schema.syncRuns.sourceId, body.source_id),
                    eq(schema.syncRuns.status, 'running'),
                ),
            )
        if (running.length > 0) {
            return new Response('already running', { status: 409 })
        }
        const id = ulid()
        await db.insert(schema.syncRuns).values({
            id,
            sourceId: body.source_id,
            syncType: body.sync_type,
            status: 'running',
        })
        return Response.json({ sync_run_id: id })
    }
    if (url === 'http://cm.test/sdk/events') {
        const [run] = await db
            .select()
            .from(schema.syncRuns)
            .where(eq(schema.syncRuns.id, body.sync_run_id))
        if (!run || run.status !== 'running') {
            return new Response('Events may only be emitted for a running sync run', {
                status: 400,
            })
        }
        emitted.push(body)
        return Response.json({ status: 'ok' })
    }
    return new Response('not found', { status: 404 })
}

async function closeRuns(sourceId: string) {
    await getTestDb()
        .update(schema.syncRuns)
        .set({ status: 'completed', completedAt: new Date() })
        .where(eq(schema.syncRuns.sourceId, sourceId))
}

let userId: string

beforeAll(async () => {
    await startTestDb()
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    emitted = []
    createCalls = 0
    vi.stubGlobal('fetch', vi.fn(fakeConnectorManager))
    userId = await createTestUser(getTestDb())
})

const actor = () => userActor({ id: userId, email: `test-${userId}@example.com` })
const person = { external_id: 'emp-1', email: 'ada@example.com', department: 'Engineering' }

describe('extension sources', () => {
    it('creates an org-wide extension source that never syncs on a schedule', async () => {
        const source = await createExtensionSource({ name: 'Directory', actor: actor() })

        expect(source.sourceType).toBe('extension')
        expect(source.integrationType).toBe('extension')
        expect(source.scope).toBe('org')
        expect(source.createdBy).toBe(userId)
        expect(source.syncIntervalSeconds).toBeNull()
    })

    it('refuses an actor that is not a user', async () => {
        await expect(
            createExtensionSource({
                name: 'Directory',
                actor: systemActor({ id: 'scim', label: 'SCIM' }),
            }),
        ).rejects.toThrow('signed-in user')
    })

    it('sends person events into one long-running realtime run', async () => {
        const source = await createExtensionSource({ name: 'Directory', actor: actor() })

        await emitPersonSync(source.id, person)
        await emitPersonDeleted(source.id, person.email)

        expect(createCalls).toBe(1)
        expect(emitted).toHaveLength(2)
        const runId = emitted[0].sync_run_id
        expect(emitted[1].sync_run_id).toBe(runId)
        expect(emitted[0].event).toMatchObject({
            type: 'person_sync',
            sync_run_id: runId,
            source_id: source.id,
            person,
        })
        expect(emitted[1].event).toMatchObject({
            type: 'person_deleted',
            sync_run_id: runId,
            email: person.email,
        })
        const [run] = await getTestDb()
            .select()
            .from(schema.syncRuns)
            .where(eq(schema.syncRuns.id, runId))
        expect(run.syncType).toBe('realtime')
    })

    it('opens a new run when the last one was closed', async () => {
        const source = await createExtensionSource({ name: 'Directory', actor: actor() })
        await emitPersonSync(source.id, person)
        const firstRun = emitted[0].sync_run_id

        await closeRuns(source.id)
        await emitPersonSync(source.id, person)

        expect(createCalls).toBe(2)
        expect(emitted[1].sync_run_id).not.toBe(firstRun)
    })

    it('retries in a fresh run when the run closes between lookup and emit', async () => {
        const source = await createExtensionSource({ name: 'Directory', actor: actor() })
        await emitPersonSync(source.id, person)
        const firstRun = emitted[0].sync_run_id

        const realFetch = vi.mocked(fetch)
        realFetch.mockImplementationOnce(async (input, init) => {
            await closeRuns(source.id)
            return fakeConnectorManager(input, init)
        })
        await emitPersonSync(source.id, person)

        expect(emitted).toHaveLength(2)
        expect(emitted[1].sync_run_id).not.toBe(firstRun)
    })

    it('rejects events for deleted or non-extension sources', async () => {
        const source = await createExtensionSource({ name: 'Directory', actor: actor() })
        await deleteExtensionSource(source.id)

        await expect(emitPersonSync(source.id, person)).rejects.toBeInstanceOf(
            ExtensionSourceNotFoundError,
        )
        await expect(deleteExtensionSource(source.id)).rejects.toBeInstanceOf(
            ExtensionSourceNotFoundError,
        )

        const connectorSourceId = ulid()
        await getTestDb().insert(schema.sources).values({
            id: connectorSourceId,
            name: 'Drive',
            sourceType: 'google_drive',
            createdBy: userId,
        })
        await expect(emitPersonSync(connectorSourceId, person)).rejects.toBeInstanceOf(
            ExtensionSourceNotFoundError,
        )
        await expect(deleteExtensionSource(connectorSourceId)).rejects.toBeInstanceOf(
            ExtensionSourceNotFoundError,
        )
        expect(emitted).toHaveLength(0)
    })

    it('marks the source deleted so cleanup removes what it reported', async () => {
        const source = await createExtensionSource({ name: 'Directory', actor: actor() })
        await deleteExtensionSource(source.id)

        const [row] = await getTestDb()
            .select()
            .from(schema.sources)
            .where(eq(schema.sources.id, source.id))
        expect(row).toMatchObject({ isDeleted: true, isActive: false })
    })
})
