import { sql } from 'drizzle-orm'
import { readDocumentsAs } from './documentRead.js'

/** Titles of the documents the user can read, by document id. Other ids are left out. */
export async function getReadableDocumentTitles(
    userEmail: string,
    documentIds: string[],
): Promise<Map<string, string>> {
    if (documentIds.length === 0) return new Map()

    const ids = sql.join(
        documentIds.map((id) => sql`${id}::text`),
        sql`, `,
    )
    const rows = await readDocumentsAs(userEmail, (tx, filter) =>
        tx.execute<{ id: string; title: string }>(sql`
            SELECT d.id, d.title
            FROM documents d
            JOIN sources s ON d.source_id = s.id
            WHERE d.id @@@ pdb.term_set(ARRAY[${ids}])
              AND s.is_deleted = FALSE
              AND ${filter}`),
    )
    return new Map(rows.map((row) => [row.id, row.title]))
}
