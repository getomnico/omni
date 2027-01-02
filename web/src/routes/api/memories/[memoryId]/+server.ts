import { error, json } from '@sveltejs/kit'
import {
    deleteMemory,
    getMemory,
    memoryFieldsSchema,
    memoryResponse,
    updateMemory,
} from '$lib/server/memory'
import type { MemoryInApproval } from '$lib/utils/memory-approval'
import type { RequestHandler } from './$types'

export const GET: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const memory = await getMemory(locals.user.id, params.memoryId)
    if (!memory) return json({ error: 'Memory not found' }, { status: 404 })
    const found: MemoryInApproval = { subject: memory.subject, content: memory.content }
    return json(found)
}

export const PUT: RequestHandler = async ({ params, request, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const userId = locals.user.id
    const body = memoryFieldsSchema.safeParse(await request.json().catch(() => null))
    if (!body.success) return json({ error: 'Invalid memory' }, { status: 400 })
    return memoryResponse(() => updateMemory(userId, params.memoryId, body.data))
}

export const DELETE: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const userId = locals.user.id
    return memoryResponse(() => deleteMemory(userId, params.memoryId))
}
