import { json } from '@sveltejs/kit'
import { z } from 'zod'
import { getConfig } from '$lib/server/config'
import { serviceFetch } from '$lib/server/service-secret'
import { EMAIL_CHOICES } from '$lib/types/scheduled-task'

const scheduleSchema = z
    .object({
        cron: z.string().optional(),
        localTime: z.string().optional(),
        timezone: z.string(),
    })
    .transform(({ cron, localTime, timezone }) => ({ cron, local_time: localTime, timezone }))

export const newTaskSchema = z.object({
    name: z.string(),
    instructions: z.string(),
    schedule: scheduleSchema,
})

export const taskChangesSchema = z
    .object({
        name: z.string().optional(),
        instructions: z.string().optional(),
        schedule: scheduleSchema.optional(),
        modelId: z.string().nullable().optional(),
        emailWhen: z.enum(EMAIL_CHOICES).optional(),
        status: z.enum(['active', 'paused']).optional(),
    })
    // JSON leaves out undefined, and omni-ai reads a missing field as unchanged.
    .transform(({ modelId, emailWhen, ...rest }) => ({
        ...rest,
        model_id: modelId,
        email_when: emailWhen,
    }))

const errorSchema = z.object({ detail: z.string() })
const createdSchema = z.object({ id: z.string() })

const UNREACHABLE = "Couldn't reach Omni's scheduler. Try again."

/** Sends a change to omni-ai and passes on its answer, or why it refused, in the user's words. */
async function send(
    userId: string,
    method: 'POST' | 'PATCH' | 'DELETE',
    path: string,
    body?: z.infer<typeof newTaskSchema> | z.infer<typeof taskChangesSchema>,
): Promise<Response> {
    try {
        const response = await serviceFetch(
            `${getConfig().services.aiServiceUrl}/scheduled-tasks${path}`,
            {
                method,
                headers: { 'x-user-id': userId, 'Content-Type': 'application/json' },
                body: body && JSON.stringify(body),
            },
        )
        if (!response.ok) {
            const refusal = errorSchema.safeParse(await response.json().catch(() => null))
            return json(
                { error: refusal.success ? refusal.data.detail : UNREACHABLE },
                { status: response.status },
            )
        }
        if (response.status === 204) return new Response(null, { status: 204 })
        return json(createdSchema.parse(await response.json()), { status: response.status })
    } catch (error) {
        console.error('Scheduled task request failed:', error)
        return json({ error: UNREACHABLE }, { status: 502 })
    }
}

const at = (taskId: string) => `/${encodeURIComponent(taskId)}`

export const createScheduledTask = (userId: string, task: z.infer<typeof newTaskSchema>) =>
    send(userId, 'POST', '', task)

export const updateScheduledTask = (
    userId: string,
    taskId: string,
    changes: z.infer<typeof taskChangesSchema>,
) => send(userId, 'PATCH', at(taskId), changes)

export const deleteScheduledTask = (userId: string, taskId: string) =>
    send(userId, 'DELETE', at(taskId))

export const runScheduledTaskNow = (userId: string, taskId: string) =>
    send(userId, 'POST', `${at(taskId)}/runs`)
