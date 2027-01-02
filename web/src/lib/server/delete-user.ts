import { and, eq } from 'drizzle-orm'
import { db } from '$lib/server/db'
import { magicLinks, sources, user, type Source } from '$lib/server/db/schema'
import { logger } from '$lib/server/logger'
import {
    cancelRunningSyncs,
    markSourcesDeleted,
    revokeSourceOAuthClient,
} from '$lib/server/sources/delete'

export type DeleteUserResult =
    | { deleted: true; removedSources: Source[] }
    | { deleted: false; sharedSources: Source[] }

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
        const sharedSources = current.filter((source) => source.scope !== 'user')
        if (sharedSources.length > 0) return { deleted: false, sharedSources }

        await markSourcesDeleted(
            tx,
            current.map((source) => source.id),
        )
        // Deleted sources stay until their documents are gone, and need an existing user.
        await tx.update(sources).set({ createdBy: deletedBy }).where(eq(sources.createdBy, userId))
        await tx.delete(magicLinks).where(eq(magicLinks.userId, userId))
        await tx.delete(user).where(eq(user.id, userId))
        return { deleted: true, removedSources: current }
    })

    if (result.deleted) {
        for (const source of result.removedSources) {
            try {
                await cancelRunningSyncs(source.id)
                await revokeSourceOAuthClient(source)
            } catch (err) {
                logger.warn(`Failed to clean up after deleted source ${source.id}`, err)
            }
        }
    }
    return result
}
