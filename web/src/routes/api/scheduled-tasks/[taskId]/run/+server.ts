import { error } from '@sveltejs/kit'
import { runScheduledTaskNow } from '$lib/server/scheduled-tasks'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    return runScheduledTaskNow(locals.user.id, params.taskId)
}
