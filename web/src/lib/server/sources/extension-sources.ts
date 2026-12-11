import { ulid } from 'ulid'
import { and, desc, eq } from 'drizzle-orm'
import { db } from '$lib/server/db'
import { sources, syncRuns, type Source } from '$lib/server/db/schema'
import { getConfig } from '$lib/server/config'
import type { Actor } from '$lib/server/extensions/events'
import { IntegrationType } from '$lib/types'

export const EXTENSION_SOURCE_TYPE = 'extension'

/** Mirrors `PersonSyncRecord` in `shared/src/models.rs`, which the indexer parses. */
export interface PersonSyncRecord {
    external_id: string
    email: string
    display_name?: string | null
    given_name?: string | null
    middle_name?: string | null
    surname?: string | null
    job_title?: string | null
    department?: string | null
    division?: string | null
    company_name?: string | null
    office_location?: string | null
    work_country?: string | null
    employee_id?: string | null
    employee_type?: string | null
    cost_center?: string | null
    grade?: string | null
    band?: string | null
    confirmation_status?: string | null
    employment_start_date?: string | null
    employment_end_date?: string | null
    phone?: string | null
    is_active?: boolean | null
    top_department?: string | null
    manager_external_id?: string | null
    source_updated_at?: string | null
}

type PersonEvent =
    | { type: 'person_sync'; sync_run_id: string; source_id: string; person: PersonSyncRecord }
    | { type: 'person_deleted'; sync_run_id: string; source_id: string; email: string }

export class ExtensionSourceNotFoundError extends Error {
    constructor(sourceId: string) {
        super(`Extension source not found: ${sourceId}`)
        this.name = 'ExtensionSourceNotFoundError'
    }
}

export class ConnectorManagerRequestError extends Error {
    constructor(
        readonly path: string,
        readonly status: number,
        readonly body: string,
    ) {
        super(`Connector manager ${path} returned ${status}: ${body}`)
        this.name = 'ConnectorManagerRequestError'
    }
}

/**
 * Creates an org-wide source that an extension owns and pushes events into.
 * The connector manager never schedules or runs a sync for it. `actor` must be
 * a signed-in user, who is recorded as the source's creator.
 */
export async function createExtensionSource({
    name,
    actor,
}: {
    name: string
    actor: Actor
}): Promise<Source> {
    if (actor.type !== 'user' || actor.id === null) {
        throw new Error('An extension source must be created by a signed-in user')
    }
    const [source] = await db
        .insert(sources)
        .values({
            id: ulid(),
            name,
            sourceType: EXTENSION_SOURCE_TYPE,
            integrationType: IntegrationType.EXTENSION,
            scope: 'org',
            createdBy: actor.id,
            syncIntervalSeconds: null,
        })
        .returning()
    return source
}

/**
 * Marks the source deleted. The connector manager then closes its sync run
 * and removes everything it reported, including its entries on people.
 */
export async function deleteExtensionSource(sourceId: string): Promise<void> {
    const deleted = await db
        .update(sources)
        .set({ isActive: false, isDeleted: true, updatedAt: new Date() })
        .where(
            and(
                eq(sources.id, sourceId),
                eq(sources.integrationType, IntegrationType.EXTENSION),
                eq(sources.isDeleted, false),
            ),
        )
        .returning({ id: sources.id })
    if (deleted.length === 0) {
        throw new ExtensionSourceNotFoundError(sourceId)
    }
}

export async function emitPersonSync(sourceId: string, record: PersonSyncRecord): Promise<void> {
    await emitWithOpenRun(sourceId, (syncRunId) => ({
        type: 'person_sync',
        sync_run_id: syncRunId,
        source_id: sourceId,
        person: record,
    }))
}

export async function emitPersonDeleted(sourceId: string, email: string): Promise<void> {
    await emitWithOpenRun(sourceId, (syncRunId) => ({
        type: 'person_deleted',
        sync_run_id: syncRunId,
        source_id: sourceId,
        email,
    }))
}

async function emitWithOpenRun(
    sourceId: string,
    buildEvent: (syncRunId: string) => PersonEvent,
): Promise<void> {
    await requireExtensionSource(sourceId)
    const syncRunId = await openSyncRun(sourceId)
    try {
        await emitEvent(sourceId, buildEvent(syncRunId))
    } catch (err) {
        // The run can close between lookup and emit (a cleanup pass, or an
        // admin cancelling it). Retry once in a fresh run; any other failure
        // repeats and is thrown.
        if (!(err instanceof ConnectorManagerRequestError) || err.status !== 400) {
            throw err
        }
        const retryRunId = await openSyncRun(sourceId)
        if (retryRunId === syncRunId) {
            throw err
        }
        await emitEvent(sourceId, buildEvent(retryRunId))
    }
}

async function requireExtensionSource(sourceId: string): Promise<void> {
    const [source] = await db
        .select({ id: sources.id })
        .from(sources)
        .where(
            and(
                eq(sources.id, sourceId),
                eq(sources.integrationType, IntegrationType.EXTENSION),
                eq(sources.isDeleted, false),
            ),
        )
        .limit(1)
    if (!source) {
        throw new ExtensionSourceNotFoundError(sourceId)
    }
}

async function findOpenSyncRun(sourceId: string): Promise<string | null> {
    const [run] = await db
        .select({ id: syncRuns.id })
        .from(syncRuns)
        .where(and(eq(syncRuns.sourceId, sourceId), eq(syncRuns.status, 'running')))
        .orderBy(desc(syncRuns.startedAt))
        .limit(1)
    return run?.id ?? null
}

/** Returns the source's running sync run, opening a new one if the last one closed. */
async function openSyncRun(sourceId: string): Promise<string> {
    const existing = await findOpenSyncRun(sourceId)
    if (existing) {
        return existing
    }
    try {
        const created = await postToConnectorManager<{ sync_run_id: string }>('/sdk/sync/create', {
            source_id: sourceId,
            sync_type: 'realtime',
        })
        return created.sync_run_id
    } catch (err) {
        // Another request opened the run first.
        if (err instanceof ConnectorManagerRequestError && err.status === 409) {
            const raced = await findOpenSyncRun(sourceId)
            if (raced) {
                return raced
            }
        }
        throw err
    }
}

async function emitEvent(sourceId: string, event: PersonEvent): Promise<void> {
    await postToConnectorManager('/sdk/events', {
        sync_run_id: event.sync_run_id,
        source_id: sourceId,
        event,
    })
}

async function postToConnectorManager<T = unknown>(path: string, body: unknown): Promise<T> {
    const response = await fetch(`${getConfig().services.connectorManagerUrl}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    })
    if (!response.ok) {
        throw new ConnectorManagerRequestError(path, response.status, await response.text())
    }
    return (await response.json()) as T
}
