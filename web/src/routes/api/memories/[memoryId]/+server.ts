import { error, json } from '@sveltejs/kit'
import { deleteMemory, memoryFieldsSchema, memoryResponse, updateMemory } from '$lib/server/memory'
import type { RequestHandler } from './$types'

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
