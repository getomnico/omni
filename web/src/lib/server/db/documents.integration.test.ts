import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { sql } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { ulid } from 'ulid'
import { createTestUser, getTestDb, startTestDb, stopTestDb } from './test-setup'
import { getReadableDocumentTitles } from './documents'
import { readDocumentsAs } from './documentRead'
import * as schema from './schema'

vi.mock('./index.js', () => ({
    get db() {
        return getTestDb()
    },
}))

const ANN = 'ann@orchard.test'
const BOB = 'bob@orchard.test'
// Shares parts of Ann's address, and is in no group.
const JOANN = 'joann@field.test'
// Would match every private document if it weren't quoted properly.
const TRICKSTER = 'x" OR public:false OR "@evil.test'
const PEOPLE = [ANN, BOB, JOANN, TRICKSTER]

const DOCUMENTS = [
    { title: 'annonly', users: [ANN], groups: [], readers: [ANN] },
    { title: 'bobonly', users: [BOB], groups: [], readers: [BOB] },
    { title: 'joannonly', users: [JOANN], groups: [], readers: [JOANN] },
    { title: 'anngroup', users: [], groups: ['team "a" OR b@orchard.test'], readers: [ANN] },
    { title: 'domainwide', users: [], groups: ['orchard.test'], readers: [ANN, BOB] },
    { title: 'everyone', public: true, users: [], groups: [], readers: PEOPLE },
    { title: 'nobody', users: [], groups: [], readers: [] },
]

let db: PostgresJsDatabase<typeof schema>
const ids: string[] = []

beforeAll(async () => {
    db = await startTestDb()
    const sourceId = ulid()
    await db.insert(schema.sources).values({
        id: sourceId,
        name: 'Drive',
        sourceType: 'google_drive',
        createdBy: await createTestUser(db),
    })
    const groupId = ulid()
    await db.execute(
        sql`INSERT INTO groups (id, source_id, email) VALUES (${groupId}, ${sourceId}, ${'team "a" OR b@orchard.test'})`,
    )
    await db.execute(
        sql`INSERT INTO group_memberships (id, group_id, member_email) VALUES (${ulid()}, ${groupId}, ${ANN})`,
    )
    for (const document of DOCUMENTS) {
        const id = ulid()
        ids.push(id)
        const permissions = JSON.stringify({
            public: document.public ?? false,
            users: document.users,
            groups: document.groups,
        })
        await db.execute(
            sql`INSERT INTO documents (id, source_id, external_id, title, permissions)
                VALUES (${id}, ${sourceId}, ${id}, ${document.title}, ${permissions}::text::jsonb)`,
        )
    }
}, 120_000)

afterAll(async () => {
    await stopTestDb()
})

function expectedFor(person: string): string[] {
    return DOCUMENTS.filter((document) => document.readers.includes(person)).map(
        (document) => document.title,
    )
}

async function titlesFor(person: string): Promise<string[]> {
    return [...(await getReadableDocumentTitles(person, ids)).values()].sort()
}

describe('getReadableDocumentTitles', () => {
    it.each(PEOPLE)('returns only what %s can read', async (person) => {
        expect(await titlesFor(person)).toEqual(expectedFor(person).sort())
    })

    it('keeps people apart when their requests share connections', async () => {
        for (let round = 0; round < 10; round++) {
            const people = [...PEOPLE, ...PEOPLE, ...PEOPLE]
            const titles = await Promise.all(people.map(titlesFor))
            people.forEach((person, i) => expect(titles[i]).toEqual(expectedFor(person).sort()))
            const [{ count }] = await db.execute<{ count: string }>(
                sql`SELECT count(*) FROM documents`,
            )
            expect(Number(count)).toBe(DOCUMENTS.length)
        }
    })

    it('applies joining and leaving a group right away', async () => {
        await db.execute(
            sql`INSERT INTO group_memberships (id, group_id, member_email)
                SELECT ${ulid()}, id, 'Bob@Orchard.TEST' FROM groups`,
        )
        expect(await titlesFor(BOB)).toEqual([...expectedFor(BOB), 'anngroup'].sort())

        await db.execute(sql`DELETE FROM group_memberships WHERE member_email = 'Bob@Orchard.TEST'`)
        expect(await titlesFor(BOB)).toEqual(expectedFor(BOB).sort())
    })

    it('refuses an empty email', async () => {
        await expect(getReadableDocumentTitles('', ids)).rejects.toThrow()
    })
})

describe('readDocumentsAs', () => {
    it('makes Postgres hide the other documents when a query has no condition', async () => {
        const rows = await readDocumentsAs(BOB, (tx) =>
            tx.execute<{ title: string }>(sql`SELECT title FROM documents ORDER BY title`),
        )
        expect(rows.map((row) => row.title)).toEqual(expectedFor(BOB).sort())
    })
})
