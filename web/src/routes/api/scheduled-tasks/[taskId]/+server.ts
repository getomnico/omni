import { error, json } from '@sveltejs/kit'
import { getScheduledTask } from '$lib/server/db/scheduled-tasks'
import {
    deleteScheduledTask,
    taskChangesSchema,
    updateScheduledTask,
} from '$lib/server/scheduled-tasks'
import type { TaskInApproval } from '$lib/utils/scheduled-task-tool'
import type { RequestHandler } from './$types'

export const GET: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const task = await getScheduledTask(locals.user.id, params.taskId)
    if (!task) return json({ error: 'Task not found' }, { status: 404 })
    const found: TaskInApproval = { name: task.name, timezone: task.schedule.timezone }
    return json(found)
}

export const PATCH: RequestHandler = async ({ params, request, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    const body = taskChangesSchema.safeParse(await request.json().catch(() => null))
    if (!body.success) return json({ error: 'Invalid change' }, { status: 400 })
    return updateScheduledTask(locals.user.id, params.taskId, body.data)
}

export const DELETE: RequestHandler = async ({ params, locals }) => {
    if (!locals.user) error(401, 'User not authenticated')
    return deleteScheduledTask(locals.user.id, params.taskId)
}
