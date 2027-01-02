import { and, eq, inArray } from 'drizzle-orm'
import { offersIndividual } from '$lib/connector-setup'
import { fetchConnectorCatalog } from '$lib/server/connector-catalog'
import { db } from '$lib/server/db'
import { AdminRequiredError, lockActiveAdmins } from '$lib/server/db/users'
import {
    approvedDomains,
    authProviders,
    connectorConfigs,
    magicLinks,
    serviceCredentials,
    sources,
    user,
    type Source,
} from '$lib/server/db/schema'
import { AuthType } from '$lib/types'
import { logger } from '$lib/server/logger'
import {
    cancelRunningSyncs,
    markSourcesDeleted,
    revokeSourceOAuthClient,
} from '$lib/server/sources/delete'

type Transaction = Parameters<Parameters<typeof db.transaction>[0]>[0]

export type DeleteUserResult =
    | { deleted: true; removedSources: Source[] }
    | { deleted: false; reason: 'not_found' }
    | { deleted: false; reason: 'shared_sources'; sharedSources: Source[] }

/**
 * The sources of a user that hold only what they connected with their own sign-in. The scope
 * alone doesn't tell, because old releases also gave some shared sources the scope 'user'. Such a
 * source has an app that users can't connect themselves, a login that isn't the user's own, or
 * the domain that only the organization setup of Google saves.
 */
async function findOwnConnections(
    tx: Transaction,
    userId: string,
    created: Source[],
    individualTypes: Set<string>,
): Promise<Source[]> {
    const candidates = created.filter(
        (source) =>
            source.scope === 'user' &&
            individualTypes.has(source.sourceType) &&
            !Object.hasOwn(source.config ?? {}, 'domain'),
    )
    if (candidates.length === 0) return []
    const logins = await tx
        .select({
            sourceId: serviceCredentials.sourceId,
            userId: serviceCredentials.userId,
            authType: serviceCredentials.authType,
        })
        .from(serviceCredentials)
        .where(
            inArray(
                serviceCredentials.sourceId,
                candidates.map((source) => source.id),
            ),
        )
    const shared = new Set(
        logins
            .filter((login) => login.userId !== userId || login.authType !== AuthType.OAUTH)
            .map((login) => login.sourceId),
    )
    return candidates.filter((source) => !shared.has(source.id))
}

/**
 * Deletes a user with the connections they made for themselves. Nothing changes when they set up
 * sources that others may use, because some of those depend on the user. Throws
 * `AdminRequiredError` when `deletedBy` isn't an active admin anymore.
 */
export async function deleteUser(userId: string, deletedBy: string): Promise<DeleteUserResult> {
    // Asked before the transaction, and only when needed: most deletions then don't depend on the
    // connector manager. A source that is added in between counts as shared.
    const hasOwnSource = await db.query.sources.findFirst({
        where: and(
            eq(sources.createdBy, userId),
            eq(sources.isDeleted, false),
            eq(sources.scope, 'user'),
        ),
    })
    const catalog = hasOwnSource ? await fetchConnectorCatalog() : []
    const individualTypes = new Set(
        catalog.filter(offersIndividual).map((entry) => entry.source_type),
    )
    const result = await db.transaction(async (tx): Promise<DeleteUserResult> => {
        if (!(await lockActiveAdmins(tx)).has(deletedBy)) {
            throw new AdminRequiredError('You are no longer an admin')
        }
        // The lock also holds back new connections of this user.
        const [target] = await tx
            .select({ id: user.id })
            .from(user)
            .where(eq(user.id, userId))
            .for('update')
        if (!target) return { deleted: false, reason: 'not_found' }
        const current = await tx
            .select()
            .from(sources)
            .where(and(eq(sources.createdBy, userId), eq(sources.isDeleted, false)))
        const own = await findOwnConnections(tx, userId, current, individualTypes)
        const sharedSources = current.filter((source) => !own.includes(source))
        if (sharedSources.length > 0) {
            return { deleted: false, reason: 'shared_sources', sharedSources }
        }

        await markSourcesDeleted(
            tx,
            own.map((source) => source.id),
        )
        // Deleted sources stay until their documents are gone, and need an existing user.
        await tx.update(sources).set({ createdBy: deletedBy }).where(eq(sources.createdBy, userId))
        await tx.delete(magicLinks).where(eq(magicLinks.userId, userId))
        await tx
            .update(approvedDomains)
            .set({ approvedBy: deletedBy })
            .where(eq(approvedDomains.approvedBy, userId))
        for (const table of [authProviders, connectorConfigs]) {
            await tx.update(table).set({ updatedBy: null }).where(eq(table.updatedBy, userId))
        }
        await tx.delete(user).where(eq(user.id, userId))
        return { deleted: true, removedSources: own }
    })

    if (result.deleted) {
        for (const source of result.removedSources) {
            for (const cleanUp of [
                () => cancelRunningSyncs(source.id),
                () => revokeSourceOAuthClient(source),
            ]) {
                try {
                    await cleanUp()
                } catch (err) {
                    logger.warn(`Failed to clean up after deleted source ${source.id}`, err)
                }
            }
        }
    }
    return result
}
