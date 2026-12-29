import { serviceFetch } from '$lib/server/service-secret'
import { ulid } from 'ulid'
import { and, eq, inArray } from 'drizzle-orm'
import { db } from '$lib/server/db'
import { sources, syncRuns, type Source } from '$lib/server/db/schema'
import { getConfig } from '$lib/server/config'
import { emitEvent, systemActor, type Actor, type RequestInfo } from '$lib/server/extensions/events'
import { getSourceById } from '$lib/server/db/sources'
import { getSourceTypeOwner } from '$lib/server/db/connectors'
import { createLogger } from '$lib/server/logger'

// A push source is an ordinary source whose data an extension sends in,
// instead of a connector pulling it. Its source type belongs to a connector
// registered with `registerPushConnector`, so the connector manager never
// starts a sync for it: not on a schedule, not from "Sync now" and not on
// create. Pushed events go into a sync run that stays open while changes keep
// arriving and completes once the source has been quiet for a while, the way a
// pull sync stays open while its connector sends events. A burst of calls, such
// as an identity provider's first sync, is one run.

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

const logger = createLogger('push-sources')

const EVENTS_PER_REQUEST = 500
/** A source's run completes after this long with no calls. */
export const RUN_IDLE_MS = 30_000
// Opening a run is refused while the connector manager is at its sync limit.
const OPEN_RUN_RETRY_DELAYS_MS = [100, 250, 500, 1000, 2000]
const RUN_NOT_RUNNING = 'Events may only be emitted for a running sync run'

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

/** Who turned a push source off or removed it, for the event. */
export interface ChangedBy {
    actor?: Actor
    request?: RequestInfo
}

// These functions run outside a request as well as in one, so the event is built from what the
// caller passes. With no actor, the extension calling is recorded as the system.
async function emitPushSourceEvent(
    name: 'source.created' | 'source.disconnected' | 'source.deleted',
    source: Source,
    actor: Actor = systemActor({ id: 'extension', label: 'Extension' }),
    request: RequestInfo = { ip: null, userAgent: null, requestId: null },
): Promise<void> {
    await emitEvent(name, {
        actor,
        occurredAt: new Date(),
        ...request,
        sourceId: source.id,
        name: source.name,
        sourceType: source.sourceType,
        scope: 'org',
    })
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
    request,
}: {
    name: string
    sourceType: string
    config?: Record<string, unknown>
    actor: Actor
    request?: RequestInfo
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
    await emitPushSourceEvent('source.created', source, actor, request)
    return source
}

/**
 * Turns the source off for good, for when whatever pushes into it lost its access. Unlike
 * `deletePushSource`, what it reported stays, and the Sources page lists it as revoked.
 * Revoking a revoked source does nothing.
 */
export async function revokePushSource(sourceId: string, by: ChangedBy = {}): Promise<void> {
    const before = await getSourceById(sourceId)
    const [found] = await db
        .update(sources)
        .set({ isActive: false, updatedAt: new Date() })
        .where(and(eq(sources.id, sourceId), eq(sources.isDeleted, false)))
        .returning()
    if (!found) {
        throw new PushSourceNotFoundError(sourceId)
    }
    forgetRun(sourceId, openRuns.get(sourceId))
    if (before?.isActive) {
        await emitPushSourceEvent('source.disconnected', found, by.actor, by.request)
    }
}

/**
 * Marks the source deleted. The connector manager then removes everything it
 * reported, including its entries on people.
 */
export async function deletePushSource(sourceId: string, by: ChangedBy = {}): Promise<void> {
    const [deleted] = await db
        .update(sources)
        .set({ isActive: false, isDeleted: true, updatedAt: new Date() })
        .where(and(eq(sources.id, sourceId), eq(sources.isDeleted, false)))
        .returning()
    if (!deleted) {
        throw new PushSourceNotFoundError(sourceId)
    }
    forgetRun(sourceId, openRuns.get(sourceId))
    await emitPushSourceEvent('source.deleted', deleted, by.actor, by.request)
}

/**
 * Sends person changes into the source's open sync run, opening one if there is
 * none. The run completes after `RUN_IDLE_MS` without calls. If sending fails,
 * the run is marked failed and the error is thrown.
 */
export async function pushPersonEvents(sourceId: string, changes: PersonChanges): Promise<void> {
    const upserts = changes.upserts ?? []
    const deletedEmails = changes.deletedEmails ?? []
    if (upserts.length === 0 && deletedEmails.length === 0) {
        return
    }
    await requireSource(sourceId)

    // Another web server may complete the run this process joined, so a run
    // that stopped running is replaced once.
    for (let attempt = 0; ; attempt++) {
        try {
            await withOpenRun(sourceId, (syncRunId) =>
                sendEvents(sourceId, syncRunId, upserts, deletedEmails),
            )
            return
        } catch (err) {
            const runEnded =
                err instanceof ConnectorManagerRequestError &&
                err.status === 400 &&
                err.body.includes(RUN_NOT_RUNNING)
            if (!runEnded || attempt > 0) {
                throw err
            }
        }
    }
}

async function sendEvents(
    sourceId: string,
    syncRunId: string,
    upserts: PersonSyncRecord[],
    deletedEmails: string[],
): Promise<void> {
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
    for (let start = 0; start < events.length; start += EVENTS_PER_REQUEST) {
        await postToConnectorManager('/sdk/events/batch', {
            sync_run_id: syncRunId,
            source_id: sourceId,
            events: events.slice(start, start + EVENTS_PER_REQUEST),
        })
    }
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

interface OpenRun {
    syncRunId: Promise<string>
    calls: number
    idleTimer: ReturnType<typeof setTimeout> | null
}

const openRuns = new Map<string, OpenRun>()

async function withOpenRun(sourceId: string, send: (syncRunId: string) => Promise<void>) {
    let run = openRuns.get(sourceId)
    if (!run) {
        const opened: OpenRun = { syncRunId: openOrJoinRun(sourceId), calls: 0, idleTimer: null }
        opened.syncRunId.catch(() => forgetRun(sourceId, opened))
        openRuns.set(sourceId, opened)
        run = opened
    }
    if (run.idleTimer) {
        clearTimeout(run.idleTimer)
        run.idleTimer = null
    }
    run.calls++
    try {
        const syncRunId = await run.syncRunId
        try {
            await send(syncRunId)
        } catch (err) {
            forgetRun(sourceId, run)
            await failRun(syncRunId, err)
            throw err
        }
    } finally {
        run.calls--
        if (run.calls === 0 && openRuns.get(sourceId) === run) {
            const idle = run
            idle.idleTimer = setTimeout(() => void completeRun(sourceId, idle), RUN_IDLE_MS)
            idle.idleTimer.unref?.()
        }
    }
}

/** Completes every open run now, without waiting for it to go idle. For shutdown. */
export async function completeOpenRuns(): Promise<void> {
    await Promise.all([...openRuns].map(([sourceId, run]) => completeRun(sourceId, run)))
}

function forgetRun(sourceId: string, run: OpenRun | undefined) {
    if (!run || openRuns.get(sourceId) !== run) {
        return
    }
    openRuns.delete(sourceId)
    if (run.idleTimer) {
        clearTimeout(run.idleTimer)
    }
}

async function completeRun(sourceId: string, run: OpenRun): Promise<void> {
    forgetRun(sourceId, run)
    try {
        await postToConnectorManager(`/sdk/sync/${await run.syncRunId}/complete`, {})
    } catch (err) {
        // The stale-run cleanup closes it instead. Events already sent stay queued.
        logger.error('Could not complete push source sync run', {
            sourceId,
            error: err instanceof Error ? err.message : String(err),
        })
    }
}

async function failRun(syncRunId: string, err: unknown): Promise<void> {
    await postToConnectorManager(`/sdk/sync/${syncRunId}/fail`, {
        error: err instanceof Error ? err.message : String(err),
    }).catch(() => undefined)
}

/**
 * Opens a run, or joins the source's running one: a run another web server
 * opened, or one this process left open before a restart.
 */
async function openOrJoinRun(sourceId: string): Promise<string> {
    for (let attempt = 0; ; attempt++) {
        try {
            const created = await postToConnectorManager<{ sync_run_id: string }>(
                '/sdk/sync/create',
                { source_id: sourceId, sync_type: 'incremental' },
            )
            return created.sync_run_id
        } catch (err) {
            if (!(err instanceof ConnectorManagerRequestError) || err.status !== 409) {
                throw err
            }
            const [running] = await db
                .select({ id: syncRuns.id })
                .from(syncRuns)
                .where(
                    and(
                        eq(syncRuns.sourceId, sourceId),
                        eq(syncRuns.status, 'running'),
                        inArray(syncRuns.syncType, ['full', 'incremental']),
                    ),
                )
                .limit(1)
            if (running) {
                return running.id
            }
            if (attempt >= OPEN_RUN_RETRY_DELAYS_MS.length) {
                throw err
            }
            await new Promise((resolve) => setTimeout(resolve, OPEN_RUN_RETRY_DELAYS_MS[attempt]))
        }
    }
}

async function postToConnectorManager<T = unknown>(path: string, body: unknown): Promise<T> {
    const response = await serviceFetch(`${getConfig().services.connectorManagerUrl}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    })
    if (!response.ok) {
        throw new ConnectorManagerRequestError(path, response.status, await response.text())
    }
    return (await response.json()) as T
}
