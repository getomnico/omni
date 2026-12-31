import { sql, type SQL } from 'drizzle-orm'
import { db } from './index.js'

type DocumentReadTransaction = Parameters<Parameters<typeof db.transaction>[0]>[0]

/**
 * Runs `read` in a transaction that can only read the documents that the user can read.
 *
 * The `begin_document_read` database function works out what those are. It also switches the
 * transaction to a role for which Postgres hides all other documents. Installs where that role
 * couldn't be created need the condition passed as `filter`, so every query on `documents` must
 * include it. The searcher and the AI service use the same function.
 *
 * Select documents by id with `id @@@ pdb.term_set(...)`. With `id = ANY(...)`, Postgres goes
 * through every document the user can read.
 */
export async function readDocumentsAs<T>(
    userEmail: string,
    read: (tx: DocumentReadTransaction, filter: SQL) => Promise<T>,
): Promise<T> {
    return db.transaction(async (tx) => {
        const [row] = await tx.execute<{ filter: string }>(
            sql`SELECT begin_document_read(${userEmail}) AS filter`,
        )
        return read(tx, sql.raw(row.filter))
    })
}
