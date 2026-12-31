import { db } from '$lib/server/db'
import { documents, sources } from '$lib/server/db/schema'
import { count, eq, desc, sql, and, or, inArray } from 'drizzle-orm'
import type { Source, SyncRun } from '$lib/server/db/schema'

export class SourcesRepository {
    async getAll(): Promise<Source[]> {
        return await db
            .select()
            .from(sources)
            .where(eq(sources.isDeleted, false))
            .orderBy(desc(sources.createdAt))
    }

    /** The sources a user may know about: all for admins, else shared ones and their own. */
    async getVisibleTo(user: { id: string; role: string }): Promise<Source[]> {
        return await db
            .select()
            .from(sources)
            .where(
                and(
                    eq(sources.isDeleted, false),
                    user.role === 'admin'
                        ? undefined
                        : or(eq(sources.scope, 'org'), eq(sources.createdBy, user.id)),
                ),
            )
    }

    async getVisibleActiveForUser(userId: string): Promise<Source[]> {
        return await db
            .select()
            .from(sources)
            .where(
                and(
                    eq(sources.isActive, true),
                    eq(sources.isDeleted, false),
                    or(
                        eq(sources.scope, 'org'),
                        and(eq(sources.scope, 'user'), eq(sources.createdBy, userId)),
                    ),
                ),
            )
    }

    async getById(sourceId: string): Promise<Source | null> {
        const result = await db.select().from(sources).where(eq(sources.id, sourceId)).limit(1)
        return result[0] ?? null
    }

    async findActiveByTypeAndCreator(
        sourceType: string,
        createdBy: string,
    ): Promise<Source | null> {
        const result = await db
            .select()
            .from(sources)
            .where(
                and(
                    eq(sources.sourceType, sourceType),
                    eq(sources.createdBy, createdBy),
                    eq(sources.isDeleted, false),
                ),
            )
            .limit(1)
        return result[0] ?? null
    }

    async getByUserId(userId: string): Promise<Source[]> {
        return await db
            .select()
            .from(sources)
            .where(
                and(
                    eq(sources.createdBy, userId),
                    eq(sources.scope, 'user'),
                    eq(sources.isDeleted, false),
                ),
            )
            .orderBy(desc(sources.createdAt))
    }

    async getUserScopeBySourceTypes(sourceTypes: string[]): Promise<Source[]> {
        if (sourceTypes.length === 0) return []
        return await db
            .select()
            .from(sources)
            .where(
                and(
                    eq(sources.scope, 'user'),
                    eq(sources.isDeleted, false),
                    inArray(sources.sourceType, sourceTypes),
                ),
            )
    }

    async getOrgWide(): Promise<Source[]> {
        return await db
            .select()
            .from(sources)
            .where(and(eq(sources.scope, 'org'), eq(sources.isDeleted, false)))
            .orderBy(desc(sources.createdAt))
    }

    async getLatestSyncRunsForSourceIds(sourceIds: string[]): Promise<Map<string, SyncRun>> {
        if (sourceIds.length === 0) {
            return new Map()
        }

        const rows = await db.execute<SyncRun>(sql`
            SELECT sr.id,
                   sr.source_id AS "sourceId",
                   sr.sync_type AS "syncType",
                   sr.started_at AS "startedAt",
                   sr.completed_at AS "completedAt",
                   sr.status,
                   sr.documents_scanned AS "documentsScanned",
                   sr.documents_processed AS "documentsProcessed",
                   sr.documents_updated AS "documentsUpdated",
                   sr.error_message AS "errorMessage",
                   sr.created_at AS "createdAt",
                   sr.updated_at AS "updatedAt"
            FROM sources s
            CROSS JOIN LATERAL (
                SELECT *
                FROM sync_runs
                WHERE source_id = s.id
                ORDER BY started_at DESC
                LIMIT 1
            ) sr
            WHERE s.id IN ${sourceIds}
              AND s.is_deleted = false
        `)

        return new Map(rows.map((sync) => [sync.sourceId, sync]))
    }

    async getDocumentCount(sourceId: string): Promise<number> {
        const [row] = await db
            .select({ count: count() })
            .from(documents)
            .where(eq(documents.sourceId, sourceId))
        return row.count
    }
}

export const sourcesRepository = new SourcesRepository()
