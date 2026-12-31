import { error, json } from '@sveltejs/kit'
import { createScheduledTask, newTaskSchema } from '$lib/server/scheduled-tasks'
import type { RequestHandler } from './$types'

export const POST: RequestHandler = async ({ request, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const body = newTaskSchema.safeParse(await request.json().catch(() => null))
    if (!body.success) return json({ error: 'Invalid task' }, { status: 400 })
    return createScheduledTask(locals.user.id, body.data)
}
