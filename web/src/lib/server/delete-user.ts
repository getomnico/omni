import { and, eq, inArray } from 'drizzle-orm'
import { db } from '$lib/server/db'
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
    | { deleted: false; sharedSources: Source[] }

/**
 * The sources that only hold what the user connected with their own sign-in. The scope alone
 * doesn't tell, because old releases also gave some sources for everyone the scope 'user'.
 */
async function findOwnConnections(
    tx: Transaction,
    userId: string,
    created: Source[],
): Promise<Source[]> {
    const ids = created.filter((source) => source.scope === 'user').map((source) => source.id)
    if (ids.length === 0) return []
    const logins = await tx
        .select({
            sourceId: serviceCredentials.sourceId,
            userId: serviceCredentials.userId,
            authType: serviceCredentials.authType,
        })
        .from(serviceCredentials)
        .where(inArray(serviceCredentials.sourceId, ids))
    return created.filter((source) => {
        const own = logins.filter((login) => login.sourceId === source.id)
        return (
            own.length > 0 &&
            own.every((login) => login.userId === userId && login.authType === AuthType.OAUTH)
        )
    })
}

/**
 * Deletes a user with the connections they made for themselves. Nothing changes when they set up
 * connections for the whole organization, because some of those depend on the user.
 */
export async function deleteUser(userId: string, deletedBy: string): Promise<DeleteUserResult> {
    const result = await db.transaction(async (tx): Promise<DeleteUserResult> => {
        // Holds back new connections of this user.
        await tx.select({ id: user.id }).from(user).where(eq(user.id, userId)).for('update')
        const current = await tx
            .select()
            .from(sources)
            .where(and(eq(sources.createdBy, userId), eq(sources.isDeleted, false)))
        const own = await findOwnConnections(tx, userId, current)
        const sharedSources = current.filter((source) => !own.includes(source))
        if (sharedSources.length > 0) return { deleted: false, sharedSources }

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
            await cancelRunningSyncs(source.id)
            try {
                await revokeSourceOAuthClient(source)
            } catch (err) {
                logger.warn(`Failed to revoke the source OAuth client for ${source.id}`, err)
            }
        }
    }
    return result
}
