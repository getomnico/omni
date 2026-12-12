import { ulid } from 'ulid'
import { and, eq } from 'drizzle-orm'
import { db } from '$lib/server/db'
import { sources, type Source } from '$lib/server/db/schema'
import { getConfig } from '$lib/server/config'
import type { Actor } from '$lib/server/extensions/events'
import { getSourceTypeOwner } from '$lib/server/db/connectors'

// A push source is an ordinary source whose data an extension sends in,
// instead of a connector pulling it. Its source type belongs to a connector
// registered with `registerPushConnector`, so the connector manager never
// starts a sync for it: not on a schedule, not from "Sync now" and not on
// create. The extension opens a short sync run for each batch of changes,
// sends the events and completes the run, the way a webhook-driven connector
// does. Short runs never trip the stale-run cleanup.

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
    /** Identity provider and HR sources set this so their values win. Unset ranks as an app. */
    directory_tier?: DirectoryTier | null
}

export type DirectoryTier = 'identity_provider' | 'hr' | 'app'

export interface PersonChanges {
    upserts?: PersonSyncRecord[]
    deletedEmails?: string[]
}

type PersonEvent =
    | { type: 'person_sync'; sync_run_id: string; source_id: string; person: PersonSyncRecord }
    | { type: 'person_deleted'; sync_run_id: string; source_id: string; email: string }

const EVENTS_PER_REQUEST = 500
// Opening a run is refused while another batch for the source is still
// running, or while the connector manager is at its sync limit.
const OPEN_RUN_RETRY_DELAYS_MS = [100, 250, 500, 1000, 2000]

export class PushSourceNotFoundError extends Error {
    constructor(sourceId: string) {
        super(`Source not found: ${sourceId}`)
        this.name = 'PushSourceNotFoundError'
    }
}

export class NotAPushSourceTypeError extends Error {
    constructor(sourceType: string) {
        super(`Source type ${sourceType} does not belong to a push connector`)
        this.name = 'NotAPushSourceTypeError'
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
 * Creates an org-wide source with no sync interval. `sourceType` must belong
 * to a push connector, registered first with `registerPushConnector`. `actor`
 * must be a signed-in user, who is recorded as the source's creator.
 */
export async function createPushSource({
    name,
    sourceType,
    config,
    actor,
}: {
    name: string
    sourceType: string
    config?: Record<string, unknown>
    actor: Actor
}): Promise<Source> {
    if (actor.type !== 'user' || actor.id === null) {
        throw new Error('A push source must be created by a signed-in user')
    }
    const owner = await getSourceTypeOwner(sourceType)
    if (owner?.deliveryMode !== 'push') {
        throw new NotAPushSourceTypeError(sourceType)
    }
    const [source] = await db
        .insert(sources)
        .values({
            id: ulid(),
            name,
            sourceType,
            scope: 'org',
            config: config ?? {},
            createdBy: actor.id,
            syncIntervalSeconds: null,
        })
        .returning()
    return source
}

/**
 * Marks the source deleted. The connector manager then removes everything it
 * reported, including its entries on people.
 */
export async function deletePushSource(sourceId: string): Promise<void> {
    const deleted = await db
        .update(sources)
        .set({ isActive: false, isDeleted: true, updatedAt: new Date() })
        .where(and(eq(sources.id, sourceId), eq(sources.isDeleted, false)))
        .returning({ id: sources.id })
    if (deleted.length === 0) {
        throw new PushSourceNotFoundError(sourceId)
    }
}

/**
 * Sends person changes into the source in one sync run, and completes the run.
 * If sending fails, the run is marked failed and the error is thrown.
 */
export async function pushPersonEvents(sourceId: string, changes: PersonChanges): Promise<void> {
    const upserts = changes.upserts ?? []
    const deletedEmails = changes.deletedEmails ?? []
    if (upserts.length === 0 && deletedEmails.length === 0) {
        return
    }
    await requireSource(sourceId)

    const syncRunId = await openSyncRun(sourceId)
    const events: PersonEvent[] = [
        ...upserts.map(
            (person): PersonEvent => ({
                type: 'person_sync',
                sync_run_id: syncRunId,
                source_id: sourceId,
                person,
            }),
        ),
        ...deletedEmails.map(
            (email): PersonEvent => ({
                type: 'person_deleted',
                sync_run_id: syncRunId,
                source_id: sourceId,
                email,
            }),
        ),
    ]
    try {
        for (let start = 0; start < events.length; start += EVENTS_PER_REQUEST) {
            await postToConnectorManager('/sdk/events/batch', {
                sync_run_id: syncRunId,
                source_id: sourceId,
                events: events.slice(start, start + EVENTS_PER_REQUEST),
            })
        }
    } catch (err) {
        await postToConnectorManager(`/sdk/sync/${syncRunId}/fail`, {
            error: err instanceof Error ? err.message : String(err),
        })
        throw err
    }
    await postToConnectorManager(`/sdk/sync/${syncRunId}/complete`, {})
}

async function requireSource(sourceId: string): Promise<void> {
    const [source] = await db
        .select({ id: sources.id })
        .from(sources)
        .where(and(eq(sources.id, sourceId), eq(sources.isDeleted, false)))
        .limit(1)
    if (!source) {
        throw new PushSourceNotFoundError(sourceId)
    }
}

async function openSyncRun(sourceId: string): Promise<string> {
    for (let attempt = 0; ; attempt++) {
        try {
            const created = await postToConnectorManager<{ sync_run_id: string }>(
                '/sdk/sync/create',
                { source_id: sourceId, sync_type: 'incremental' },
            )
            return created.sync_run_id
        } catch (err) {
            const retryable =
                err instanceof ConnectorManagerRequestError &&
                err.status === 409 &&
                attempt < OPEN_RUN_RETRY_DELAYS_MS.length
            if (!retryable) {
                throw err
            }
            await new Promise((resolve) => setTimeout(resolve, OPEN_RUN_RETRY_DELAYS_MS[attempt]))
        }
    }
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
