import { error } from '@sveltejs/kit'
import { listMemoryRevisions, memoryResponse } from '$lib/server/memory'
import type { RequestHandler } from './$types'

export const GET: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const userId = locals.user.id
    return memoryResponse(async () => ({
        revisions: await listMemoryRevisions(userId, params.memoryId),
    }))
}
