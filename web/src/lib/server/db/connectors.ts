import { eq } from 'drizzle-orm'
import { db } from './index'
import { connectors, sourceTypes } from './schema'

/**
 * Connectors and the source types they own.
 *
 * Every connector is one row in `connectors`, whatever its origin. Each source type
 * slug belongs to exactly one connector (`source_types`), and `sources.source_type`
 * references it, so a source's connector is one join away.
 *
 * How data arrives (`DeliveryMode`):
 *  - 'pull': a connector container that the connector manager syncs on a schedule
 *  - 'push': something outside Omni sends data in (e.g. SCIM). Never scheduled.
 *  - 'none': actions only, no data sync (remote MCP servers)
 *
 * Slugs are permanent (copies live in documents, search filters and events); use
 * aliases for friendlier names. Slug and alias rules are enforced by the database.
 * Native connector containers register through the connector manager; use
 * `registerPushConnector` for sources that deliver data without a container.
 */
export type ConnectorOrigin = 'built_in' | 'external' | 'enterprise' | 'remote_mcp'
export type DeliveryMode = 'pull' | 'push' | 'none'

export interface SourceTypeRegistration {
    slug: string
    aliases?: string[]
    defaultSyncIntervalSeconds?: number
}

export interface ConnectorRegistration {
    id: string
    displayName: string
    origin: ConnectorOrigin
    deliveryMode: DeliveryMode
    sourceTypes: SourceTypeRegistration[]
}

export class SourceTypeConflictError extends Error {}

// Accepts the root database or a transaction.
type Executor = Pick<typeof db, 'select' | 'insert' | 'update'>

const UNIQUE_VIOLATION = '23505'
const CHECK_VIOLATION = '23514'

function databaseErrorCode(err: unknown): string | undefined {
    const code =
        (err as { code?: unknown } | null)?.code ??
        (err as { cause?: { code?: unknown } })?.cause?.code
    return typeof code === 'string' ? code : undefined
}

/**
 * Creates or updates a connector and its source types. Throws SourceTypeConflictError
 * when a slug belongs to another connector or a slug or alias collides with another
 * type's name.
 */
export async function registerConnector(
    registration: ConnectorRegistration,
    executor: Executor = db,
): Promise<void> {
    const [existing] = await executor
        .select()
        .from(connectors)
        .where(eq(connectors.id, registration.id))
    if (existing) {
        if (
            existing.deliveryMode !== registration.deliveryMode ||
            existing.origin !== registration.origin
        ) {
            throw new SourceTypeConflictError(
                `Connector ${registration.id} is already registered as ${existing.origin} with ${existing.deliveryMode} delivery`,
            )
        }
        await executor
            .update(connectors)
            .set({ displayName: registration.displayName, updatedAt: new Date() })
            .where(eq(connectors.id, registration.id))
    } else {
        await executor.insert(connectors).values({
            id: registration.id,
            displayName: registration.displayName,
            origin: registration.origin,
            deliveryMode: registration.deliveryMode,
        })
    }

    for (const sourceType of registration.sourceTypes) {
        const [owner] = await executor
            .select({ connectorId: sourceTypes.connectorId })
            .from(sourceTypes)
            .where(eq(sourceTypes.slug, sourceType.slug))
        if (owner && owner.connectorId !== registration.id) {
            throw new SourceTypeConflictError(
                `Source type ${sourceType.slug} is owned by connector ${owner.connectorId}`,
            )
        }
        try {
            // setWhere matters under concurrency: a registration that lost the race must not
            // overwrite the winner's row.
            const written = await executor
                .insert(sourceTypes)
                .values({
                    slug: sourceType.slug,
                    connectorId: registration.id,
                    aliases: sourceType.aliases ?? [],
                    defaultSyncIntervalSeconds: sourceType.defaultSyncIntervalSeconds ?? null,
                })
                .onConflictDoUpdate({
                    target: sourceTypes.slug,
                    set: { aliases: sourceType.aliases ?? [] },
                    setWhere: eq(sourceTypes.connectorId, registration.id),
                })
                .returning({ slug: sourceTypes.slug })
            if (written.length === 0) {
                throw new SourceTypeConflictError(
                    `Source type ${sourceType.slug} is owned by another connector`,
                )
            }
        } catch (err) {
            const code = databaseErrorCode(err)
            if (code === UNIQUE_VIOLATION || code === CHECK_VIOLATION) {
                throw new SourceTypeConflictError(
                    `Invalid or conflicting source type ${sourceType.slug}: ${(err as Error).message}`,
                )
            }
            throw err
        }
    }
}

/**
 * Registers a connector that delivers data without a container, such as SCIM
 * provisioning. The connector manager never schedules its sources.
 */
export async function registerPushConnector(
    registration: Omit<ConnectorRegistration, 'deliveryMode' | 'origin'> & {
        origin?: ConnectorOrigin
    },
    executor: Executor = db,
): Promise<void> {
    await registerConnector(
        { ...registration, origin: registration.origin ?? 'enterprise', deliveryMode: 'push' },
        executor,
    )
}

export interface SourceTypeOwner {
    slug: string
    connectorId: string
    deliveryMode: DeliveryMode
    defaultSyncIntervalSeconds: number | null
}

export async function getSourceTypeOwner(slug: string): Promise<SourceTypeOwner | null> {
    const [row] = await db
        .select({
            slug: sourceTypes.slug,
            connectorId: sourceTypes.connectorId,
            deliveryMode: connectors.deliveryMode,
            defaultSyncIntervalSeconds: sourceTypes.defaultSyncIntervalSeconds,
        })
        .from(sourceTypes)
        .innerJoin(connectors, eq(connectors.id, sourceTypes.connectorId))
        .where(eq(sourceTypes.slug, slug))
    return row ? { ...row, deliveryMode: row.deliveryMode as DeliveryMode } : null
}

/** The delivery mode of each source type's connector, keyed by slug. */
export async function listDeliveryModes(): Promise<Map<string, DeliveryMode>> {
    const rows = await db
        .select({ slug: sourceTypes.slug, deliveryMode: connectors.deliveryMode })
        .from(sourceTypes)
        .innerJoin(connectors, eq(connectors.id, sourceTypes.connectorId))
    return new Map(rows.map((row) => [row.slug, row.deliveryMode as DeliveryMode]))
}

/** True when the name is a registered connector id or source type slug. */
export async function isRegisteredProviderName(name: string): Promise<boolean> {
    const [bySlug] = await db
        .select({ slug: sourceTypes.slug })
        .from(sourceTypes)
        .where(eq(sourceTypes.slug, name))
    if (bySlug) return true
    const [byId] = await db
        .select({ id: connectors.id })
        .from(connectors)
        .where(eq(connectors.id, name))
    return Boolean(byId)
}
