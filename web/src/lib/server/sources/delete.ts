import { and, eq, inArray } from 'drizzle-orm'
import { db } from '$lib/server/db'
import { getConfig } from '$lib/server/config'
import { serviceCredentials, sources, syncRuns, type Source } from '$lib/server/db/schema'
import { logger } from '$lib/server/logger'
import {
    clientConfigProviderForSource,
    getOAuthConfigForSource,
    getOAuthManifestForSourceType,
    isAutoManagedOAuthProvider,
    removeDynamicallyRegisteredClient,
} from '$lib/server/oauth/connectorOAuth'
import { serviceFetch } from '$lib/server/service-secret'

const CANCEL_TIMEOUT_MS = 10_000

type Transaction = Parameters<Parameters<typeof db.transaction>[0]>[0]

/** The connector manager removes the documents afterwards, and then the sources themselves. */
export async function markSourcesDeleted(tx: Transaction, sourceIds: string[]): Promise<void> {
    if (sourceIds.length === 0) return
    await tx.delete(serviceCredentials).where(inArray(serviceCredentials.sourceId, sourceIds))
    await tx
        .update(sources)
        .set({ isActive: false, isDeleted: true, updatedAt: new Date() })
        .where(inArray(sources.id, sourceIds))
}

export async function cancelRunningSyncs(sourceId: string): Promise<void> {
    const runningSyncs = await db.query.syncRuns.findMany({
        where: and(eq(syncRuns.sourceId, sourceId), eq(syncRuns.status, 'running')),
    })
    for (const sync of runningSyncs) {
        try {
            await serviceFetch(
                `${getConfig().services.connectorManagerUrl}/sync/${sync.id}/cancel`,
                { method: 'POST', signal: AbortSignal.timeout(CANCEL_TIMEOUT_MS) },
            )
        } catch (err) {
            logger.warn(`Failed to cancel sync ${sync.id} for source ${sourceId}`, err)
        }
    }
}

/**
 * Revokes the OAuth client that was registered only for this source, if there is one, and removes
 * its encrypted local metadata. The connector manifest owns the source-key template, so this
 * stays provider-agnostic. Throws when the provider doesn't confirm.
 */
export async function revokeSourceOAuthClient(source: Source): Promise<void> {
    const manifest =
        (await getOAuthConfigForSource(source)) ??
        (await getOAuthManifestForSourceType(source.sourceType))
    if (!manifest?.client_config_provider_template || !isAutoManagedOAuthProvider(manifest)) return
    const provider = clientConfigProviderForSource(manifest, source.id)
    if (provider !== manifest.provider) await removeDynamicallyRegisteredClient(provider)
}
