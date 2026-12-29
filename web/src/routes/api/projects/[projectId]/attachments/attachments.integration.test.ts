import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import { sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { createTestUser, getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'

vi.mock('$lib/server/db/index.js', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/ai-models.js', () => ({
    fetchAIModels: async () => new Map(),
    isAutoAvailable: () => false,
    modelRouting: () => null,
}))

import { ProjectAttachmentRepository, ProjectRepository } from '$lib/server/db/projects.js'
import { load } from '../../../../(app)/projects/[projectId]/+page.server.js'
import { POST } from './+server.js'

interface Permissions {
    public: boolean
    users: string[]
    groups: string[]
}

const sourceId = ulid()
const groupEmail = 'engineering@groups.test'
let user: { id: string; email: string; isActive: boolean }
let projectId: string

beforeAll(async () => {
    const db = await startTestDb()
    const userId = await createTestUser(db)
    user = { id: userId, email: `test-${userId}@example.com`, isActive: true }
    projectId = (await new ProjectRepository(db).create(userId, 'Launch')).id

    const groupId = ulid()
    await db.execute(sql`
        INSERT INTO sources (id, name, source_type, created_by, scope)
        VALUES (${sourceId}, 'Drive', 'google_drive', ${userId}, 'org')`)
    await db.execute(sql`
        INSERT INTO groups (id, source_id, email) VALUES (${groupId}, ${sourceId}, ${groupEmail})`)
    await db.execute(sql`
        INSERT INTO group_memberships (id, group_id, member_email)
        VALUES (${ulid()}, ${groupId}, ${user.email.toUpperCase()})`)
}, 120_000)

afterAll(stopTestDb)

async function addDocument(title: string, permissions: Partial<Permissions>): Promise<string> {
    const id = ulid()
    const value: Permissions = { public: false, users: [], groups: [], ...permissions }
    await getTestDb().execute(sql`
        INSERT INTO documents (id, source_id, external_id, title, permissions)
        VALUES (${id}, ${sourceId}, ${id}, ${title}, ${JSON.stringify(value)}::text::jsonb)`)
    return id
}

function attach(documentId: string) {
    return POST({
        params: { projectId },
        locals: { user },
        request: new Request('http://omni.test/', {
            method: 'POST',
            body: JSON.stringify({ attachmentType: 'document', documentId }),
        }),
    } as unknown as Parameters<typeof POST>[0])
}

interface PageAttachment {
    documentId: string | null
    title: string | null
}

async function titlesOnPage() {
    const data = await load({
        params: { projectId },
        locals: { user, session: {} },
    } as unknown as Parameters<typeof load>[0])
    if (!data) throw new Error('The project page returned no data')
    const attachments: PageAttachment[] = data.attachments
    return new Map(attachments.map(({ documentId, title }) => [documentId, title]))
}

it('attaches documents the person can read', async () => {
    const readable = [
        await addDocument('Public', { public: true }),
        await addDocument('Shared', { users: [user.email] }),
        await addDocument('Domain', { groups: ['example.com'] }),
        await addDocument('Group', { groups: [groupEmail] }),
    ]
    for (const id of readable) expect((await attach(id)).status).toBe(200)

    const titles = await titlesOnPage()
    expect(readable.map((id) => titles.get(id))).toEqual(['Public', 'Shared', 'Domain', 'Group'])
})

it('answers the same for unavailable and missing documents', async () => {
    const unavailable = await addDocument('Other', { users: ['someone@example.com'] })

    for (const id of [unavailable, ulid()]) {
        const response = await attach(id)
        expect(response.status).toBe(404)
        expect(await response.json()).toEqual({ error: 'Document not found' })
    }
})

it('shows titles only while the person can read the document', async () => {
    const id = await addDocument('Notes', { users: [user.email] })
    await new ProjectAttachmentRepository().add(projectId, { type: 'document', documentId: id })
    expect((await titlesOnPage()).get(id)).toBe('Notes')

    await getTestDb().execute(sql`
        UPDATE documents SET permissions = '{"public": false, "users": [], "groups": []}'
        WHERE id = ${id}`)
    expect((await titlesOnPage()).get(id)).toBe('Unavailable document')
})
