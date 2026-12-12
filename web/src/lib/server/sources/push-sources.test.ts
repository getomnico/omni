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

const { registerPushConnector } = await import('$lib/server/db/connectors')
const {
    NotAPushSourceTypeError,
    ConnectorManagerRequestError,
    createPushSource,
    deletePushSource,
    pushPersonEvents,
    PushSourceNotFoundError,
} = await import('./push-sources')
const { userActor, systemActor } = await import('$lib/server/extensions/events')

interface EmittedBatch {
    sync_run_id: string
    source_id: string
    events: { type: string; sync_run_id: string; source_id: string }[]
}

let batches: EmittedBatch[]
let rejectBatches: boolean

// Stands in for the connector manager's SDK endpoints, with the same rules:
// one running run per source, and events only into a running run.
async function fakeConnectorManager(input: string | URL | Request, init?: RequestInit) {
    const db = getTestDb()
    const path = String(input).replace('http://cm.test', '')
    const body = JSON.parse(String(init?.body))
    if (path === '/sdk/sync/create') {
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
            return new Response('Sync already running', { status: 409 })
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
    if (path === '/sdk/events/batch') {
        const [run] = await db
            .select()
            .from(schema.syncRuns)
            .where(eq(schema.syncRuns.id, body.sync_run_id))
        if (rejectBatches || !run || run.status !== 'running') {
            return new Response('Events may only be emitted for a running sync run', {
                status: 400,
            })
        }
        batches.push(body)
        return Response.json({ status: 'ok' })
    }
    const finish = path.match(/^\/sdk\/sync\/([^/]+)\/(complete|fail)$/)
    if (finish) {
        await db
            .update(schema.syncRuns)
            .set({
                status: finish[2] === 'complete' ? 'completed' : 'failed',
                errorMessage: finish[2] === 'fail' ? body.error : null,
                completedAt: new Date(),
            })
            .where(eq(schema.syncRuns.id, finish[1]))
        return Response.json({ status: 'ok' })
    }
    return new Response('not found', { status: 404 })
}

async function runsFor(sourceId: string) {
    return getTestDb().select().from(schema.syncRuns).where(eq(schema.syncRuns.sourceId, sourceId))
}

let userId: string

beforeAll(async () => {
    await startTestDb()
    await registerPushConnector({
        id: 'test_directory',
        displayName: 'Test directory',
        sourceTypes: [{ slug: 'test_directory' }],
    })
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    batches = []
    rejectBatches = false
    vi.stubGlobal('fetch', vi.fn(fakeConnectorManager))
    userId = await createTestUser(getTestDb())
})

const actor = () => userActor({ id: userId, email: `test-${userId}@example.com` })
const ada = {
    external_id: 'emp-1',
    email: 'ada@example.com',
    department: 'Engineering',
    directory_tier: 'identity_provider' as const,
}
const grace = { external_id: 'emp-2', email: 'grace@example.com' }

async function newSource() {
    return createPushSource({
        name: 'Directory',
        sourceType: 'test_directory',
        config: { vendor: 'test' },
        actor: actor(),
    })
}

describe('push sources', () => {
    it('creates an ordinary org-wide source with no sync interval', async () => {
        const source = await newSource()

        expect(source).toMatchObject({
            sourceType: 'test_directory',
            integrationType: 'connector',
            scope: 'org',
            createdBy: userId,
            syncIntervalSeconds: null,
            config: { vendor: 'test' },
        })
    })

    it('refuses a source type that a pull connector owns', async () => {
        await expect(
            createPushSource({ name: 'Drive', sourceType: 'google_drive', actor: actor() }),
        ).rejects.toBeInstanceOf(NotAPushSourceTypeError)
        await expect(
            createPushSource({ name: 'Unknown', sourceType: 'not_registered', actor: actor() }),
        ).rejects.toBeInstanceOf(NotAPushSourceTypeError)
    })

    it('refuses an actor that is not a user', async () => {
        await expect(
            createPushSource({
                name: 'Directory',
                sourceType: 'test_directory',
                actor: systemActor({ id: 'scim', label: 'SCIM' }),
            }),
        ).rejects.toThrow('signed-in user')
    })

    it('sends a batch of changes in one run and completes it', async () => {
        const source = await newSource()

        await pushPersonEvents(source.id, { upserts: [ada, grace], deletedEmails: ['old@x.com'] })

        const [run] = await runsFor(source.id)
        expect(run).toMatchObject({ status: 'completed', syncType: 'incremental' })
        expect(batches).toHaveLength(1)
        expect(batches[0].sync_run_id).toBe(run.id)
        expect(batches[0].events.map((event) => event.type)).toEqual([
            'person_sync',
            'person_sync',
            'person_deleted',
        ])
        expect(batches[0].events[0]).toMatchObject({
            sync_run_id: run.id,
            source_id: source.id,
            person: ada,
        })
        expect(batches[0].events[2]).toMatchObject({ email: 'old@x.com' })
    })

    it('opens a new run for each batch', async () => {
        const source = await newSource()

        await pushPersonEvents(source.id, { upserts: [ada] })
        await pushPersonEvents(source.id, { deletedEmails: [ada.email] })

        const runs = await runsFor(source.id)
        expect(runs.map((run) => run.status)).toEqual(['completed', 'completed'])
        expect(new Set(batches.map((batch) => batch.sync_run_id)).size).toBe(2)
    })

    it('waits for a batch still running for the same source', async () => {
        const source = await newSource()
        const blockingRun = ulid()
        await getTestDb().insert(schema.syncRuns).values({
            id: blockingRun,
            sourceId: source.id,
            syncType: 'incremental',
            status: 'running',
        })
        setTimeout(() => {
            // Drizzle queries run only when awaited or `.then` is called.
            void getTestDb()
                .update(schema.syncRuns)
                .set({ status: 'completed' })
                .where(eq(schema.syncRuns.id, blockingRun))
                .then()
        }, 200)

        await pushPersonEvents(source.id, { upserts: [ada] })

        expect(batches).toHaveLength(1)
        expect(batches[0].sync_run_id).not.toBe(blockingRun)
    })

    it('marks the run failed when the connector manager rejects the events', async () => {
        const source = await newSource()
        rejectBatches = true

        await expect(pushPersonEvents(source.id, { upserts: [ada] })).rejects.toBeInstanceOf(
            ConnectorManagerRequestError,
        )

        const [run] = await runsFor(source.id)
        expect(run.status).toBe('failed')
        expect(run.errorMessage).toContain('running sync run')
    })

    it('sends nothing for an empty batch', async () => {
        const source = await newSource()

        await pushPersonEvents(source.id, {})

        expect(fetch).not.toHaveBeenCalled()
        expect(await runsFor(source.id)).toHaveLength(0)
    })

    it('deletes the source so cleanup removes what it reported', async () => {
        const source = await newSource()
        await deletePushSource(source.id)

        const [row] = await getTestDb()
            .select()
            .from(schema.sources)
            .where(eq(schema.sources.id, source.id))
        expect(row).toMatchObject({ isDeleted: true, isActive: false })
        await expect(pushPersonEvents(source.id, { upserts: [ada] })).rejects.toBeInstanceOf(
            PushSourceNotFoundError,
        )
        await expect(deletePushSource(source.id)).rejects.toBeInstanceOf(PushSourceNotFoundError)
    })
})
