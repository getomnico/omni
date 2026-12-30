import type { EmailWhen, TaskStatus } from '$lib/types/scheduled-task'
import { responseErrorMessage } from '$lib/utils/response-error'
import type { ScheduleRequest } from '$lib/utils/task-schedule'

export interface NewTaskRequest {
    name: string
    instructions: string
    schedule: ScheduleRequest
}

export interface TaskChangesRequest {
    name?: string
    instructions?: string
    schedule?: ScheduleRequest
    modelId?: string | null
    emailWhen?: EmailWhen
    status?: TaskStatus
}

/** Throws an error with a message for the user if the server refuses. */
async function send(
    method: 'POST' | 'PATCH' | 'DELETE',
    path: string,
    body?: NewTaskRequest | TaskChangesRequest,
): Promise<void> {
    let response: Response
    try {
        response = await fetch(`/api/scheduled-tasks${path}`, {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: body && JSON.stringify(body),
        })
    } catch {
        throw new Error("Couldn't reach the server. Try again.")
    }
    if (!response.ok) {
        throw new Error(await responseErrorMessage(response, "That didn't work. Try again."))
    }
}

export const createTask = (task: NewTaskRequest) => send('POST', '', task)
export const changeTask = (taskId: string, changes: TaskChangesRequest) =>
    send('PATCH', `/${taskId}`, changes)
export const deleteTask = (taskId: string) => send('DELETE', `/${taskId}`)
export const runTaskNow = (taskId: string) => send('POST', `/${taskId}/run`)
