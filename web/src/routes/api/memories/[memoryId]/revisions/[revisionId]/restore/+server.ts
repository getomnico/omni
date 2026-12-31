import { error } from '@sveltejs/kit'
import { memoryResponse, restoreMemoryRevision } from '$lib/server/memory'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const userId = locals.user.id
    return memoryResponse(() => restoreMemoryRevision(userId, params.memoryId, params.revisionId))
}
