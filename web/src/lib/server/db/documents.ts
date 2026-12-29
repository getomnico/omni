import { sql } from 'drizzle-orm'
import { db } from './index.js'

function permissionTerm(field: 'users' | 'groups', value: string): string {
    return `${field}:"${value.replaceAll('\\', '\\\\').replaceAll('"', '\\"')}"`
}

/**
 * Titles of the documents the user can read, by document id. Other ids are left out.
 * The access rules match `generate_permission_filter` in the shared Rust crate.
 */
export async function getReadableDocumentTitles(
    userEmail: string,
    documentIds: string[],
): Promise<Map<string, string>> {
    if (documentIds.length === 0) return new Map()

    const groups = await db.execute<{ email: string }>(sql`
        SELECT DISTINCT g.email
        FROM groups g
        JOIN group_memberships gm ON gm.group_id = g.id
        WHERE lower(gm.member_email) = lower(${userEmail})`)

    const terms = ['public:true', permissionTerm('users', userEmail)]
    const domain = userEmail.split('@')[1]
    if (domain) terms.push(permissionTerm('groups', domain))
    terms.push(...groups.map((group) => permissionTerm('groups', group.email)))

    const ids = sql.join(
        documentIds.map((id) => sql`${id}`),
        sql`, `,
    )
    const rows = await db.execute<{ id: string; title: string }>(sql`
        SELECT d.id, d.title
        FROM documents d
        JOIN sources s ON d.source_id = s.id
        WHERE d.id IN (${ids})
          AND s.is_deleted = FALSE
          AND d.permissions @@@ ${terms.join(' OR ')}`)
    return new Map(rows.map((row) => [row.id, row.title]))
}
