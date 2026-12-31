import { serviceFetch } from '$lib/server/service-secret'
import { z } from 'zod'
import { json } from '@sveltejs/kit'
import { getConfig } from '$lib/server/config'
import { PERSONAL_MEMORY_FILTER, type Memory, type MemoryRevision } from '$lib/types/memory'

const NOTES_PAGE_SIZE = 50
// Core entries are capped per location, so one page holds them all.
const CORE_PAGE_SIZE = 1000
const MAX_PAGE_SIZE = 1000

const kindSchema = z.enum(['core', 'note'])
const sourceSchema = z.enum(['assistant', 'user', 'import'])

const memorySchema = z
    .object({
        id: z.string(),
        scope: z.enum(['user', 'project']),
        project_id: z.string().nullable(),
        kind: kindSchema,
        subject: z.string(),
        content: z.string(),
        source: sourceSchema,
        source_chat_id: z.string().nullable(),
        expires_at: z.string().nullable(),
        created_at: z.string(),
        updated_at: z.string(),
    })
    .transform(
        (m): Memory => ({
            id: m.id,
            scope: m.scope,
            projectId: m.project_id,
            kind: m.kind,
            subject: m.subject,
            content: m.content,
            source: m.source,
            sourceChatId: m.source_chat_id,
            expiresAt: m.expires_at,
            createdAt: m.created_at,
            updatedAt: m.updated_at,
        }),
    )

const listSchema = z.object({ memories: z.array(memorySchema), has_more: z.boolean() })

const revisionsSchema = z.object({
    revisions: z.array(
        z
            .object({
                id: z.string(),
                subject: z.string(),
                content: z.string(),
                source: sourceSchema,
                source_chat_id: z.string().nullable(),
                written_at: z.string(),
                replaced_at: z.string(),
            })
            .transform(
                (r): MemoryRevision => ({
                    id: r.id,
                    subject: r.subject,
                    content: r.content,
                    source: r.source,
                    sourceChatId: r.source_chat_id,
                    writtenAt: r.written_at,
                    replacedAt: r.replaced_at,
                }),
            ),
    ),
})

const errorSchema = z.object({ detail: z.string() })

export const memoryFieldsSchema = z.object({
    kind: kindSchema,
    subject: z.string(),
    content: z.string(),
})

export const newMemorySchema = memoryFieldsSchema.extend({ projectId: z.string().nullable() })

export class MemoryRequestError extends Error {
    constructor(
        readonly status: number,
        message: string,
    ) {
        super(message)
        this.name = 'MemoryRequestError'
    }
}

async function request(userId: string, path: string, init: RequestInit = {}): Promise<unknown> {
    const { services } = getConfig()
    const response = await serviceFetch(`${services.aiServiceUrl}/memories${path}`, {
        ...init,
        headers: { 'x-user-id': userId, 'Content-Type': 'application/json' },
    })
    if (!response.ok) {
        const body = errorSchema.safeParse(await response.json().catch(() => null))
        throw new MemoryRequestError(
            response.status,
            body.success ? body.data.detail : "Couldn't reach memory. Try again.",
        )
    }
    return response.json()
}

export type MemoryListQuery = {
    kind: Memory['kind']
    /** A project id, `PERSONAL_MEMORY_FILTER`, or null for everything. */
    project: string | null
    search: string | null
    limit: number
}

export async function listMemories(
    userId: string,
    { kind, project, search, limit }: MemoryListQuery,
): Promise<{ memories: Memory[]; hasMore: boolean }> {
    const params = new URLSearchParams({ kind, limit: String(limit) })
    if (project === PERSONAL_MEMORY_FILTER) params.set('scope', 'user')
    else if (project) params.set('project_id', project)
    if (search) params.set('q', search)
    const body = listSchema.parse(await request(userId, `?${params}`))
    return { memories: body.memories, hasMore: body.has_more }
}

export async function getMemory(userId: string, memoryId: string): Promise<Memory | null> {
    try {
        return memorySchema.parse(await request(userId, `/${encodeURIComponent(memoryId)}`))
    } catch (error) {
        if (error instanceof MemoryRequestError && error.status === 404) return null
        throw error
    }
}

export async function createMemory(
    userId: string,
    { projectId, ...fields }: z.infer<typeof newMemorySchema>,
): Promise<Memory> {
    return memorySchema.parse(
        await request(userId, '', {
            method: 'POST',
            body: JSON.stringify({ ...fields, project_id: projectId }),
        }),
    )
}

export async function updateMemory(
    userId: string,
    memoryId: string,
    fields: z.infer<typeof memoryFieldsSchema>,
): Promise<Memory> {
    return memorySchema.parse(
        await request(userId, `/${encodeURIComponent(memoryId)}`, {
            method: 'PUT',
            body: JSON.stringify(fields),
        }),
    )
}

export async function deleteMemory(userId: string, memoryId: string): Promise<void> {
    await request(userId, `/${encodeURIComponent(memoryId)}`, { method: 'DELETE' })
}

export async function deleteAllMemories(userId: string, project: string | null): Promise<void> {
    const params = new URLSearchParams()
    if (project === PERSONAL_MEMORY_FILTER) params.set('scope', 'user')
    else if (project) params.set('project_id', project)
    await request(userId, `?${params}`, { method: 'DELETE' })
}

export async function listMemoryRevisions(
    userId: string,
    memoryId: string,
): Promise<MemoryRevision[]> {
    const body = await request(userId, `/${encodeURIComponent(memoryId)}/revisions`)
    return revisionsSchema.parse(body).revisions
}

export async function restoreMemoryRevision(
    userId: string,
    memoryId: string,
    revisionId: string,
): Promise<Memory> {
    const path = `/${encodeURIComponent(memoryId)}/revisions/${encodeURIComponent(revisionId)}/restore`
    return memorySchema.parse(await request(userId, path, { method: 'POST' }))
}

/** What the memory pages show, read from the URL's `q`, `notes` and `entry` parameters. */
export async function loadMemoryPage(userId: string, url: URL, project: string | null) {
    const search = url.searchParams.get('q')?.trim() || null
    const requested = Number(url.searchParams.get('notes'))
    const noteLimit =
        Number.isInteger(requested) && requested > NOTES_PAGE_SIZE
            ? Math.min(requested, MAX_PAGE_SIZE)
            : NOTES_PAGE_SIZE
    const entryId = url.searchParams.get('entry')

    try {
        const [core, notes, entry] = await Promise.all([
            listMemories(userId, { kind: 'core', project, search, limit: CORE_PAGE_SIZE }),
            listMemories(userId, { kind: 'note', project, search, limit: noteLimit }),
            entryId ? getMemory(userId, entryId) : null,
        ])
        return {
            failed: false,
            search,
            core: core.memories,
            notes: notes.memories,
            moreNotes:
                notes.hasMore && noteLimit < MAX_PAGE_SIZE ? noteLimit + NOTES_PAGE_SIZE : null,
            entry,
            entryMissing: entryId !== null && entry === null,
        }
    } catch (error) {
        console.error('Failed to load memory:', error)
        return {
            failed: true,
            search,
            core: [],
            notes: [],
            moreNotes: null,
            entry: null,
            entryMissing: false,
        }
    }
}

export type MemoryPageData = Awaited<ReturnType<typeof loadMemoryPage>>

/** Runs a memory write for an API route and reports refusals in the user's words. */
export async function memoryResponse(run: () => Promise<unknown>): Promise<Response> {
    try {
        return json((await run()) ?? {})
    } catch (error) {
        if (error instanceof MemoryRequestError) {
            return json({ error: error.message }, { status: error.status })
        }
        console.error('Memory request failed:', error)
        return json({ error: "Couldn't reach memory. Try again." }, { status: 502 })
    }
}
