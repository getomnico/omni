import { error, json } from '@sveltejs/kit'
import {
    createMemory,
    deleteAllMemories,
    memoryResponse,
    newMemorySchema,
} from '$lib/server/memory'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ request, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const userId = locals.user.id
    const body = newMemorySchema.safeParse(await request.json().catch(() => null))
    if (!body.success) return json({ error: 'Invalid memory' }, { status: 400 })
    return memoryResponse(() => createMemory(userId, body.data))
}

export const DELETE: RequestHandler = async ({ url, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const userId = locals.user.id
    return memoryResponse(() => deleteAllMemories(userId, url.searchParams.get('project')))
}
