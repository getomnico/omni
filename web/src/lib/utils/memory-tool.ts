import { z } from 'zod'
import type { ToolMessageContent } from '$lib/types/message'

export const SAVE_MEMORY_TOOL_NAME = 'save_memory'
export const DELETE_MEMORY_TOOL_NAME = 'delete_memory'

const savedSchema = z.object({
    status: z.literal('saved'),
    memory: z.object({
        id: z.string(),
        scope: z.enum(['user', 'project']),
        project_id: z.string().nullable(),
    }),
})

export type SavedMemory = z.infer<typeof savedSchema>['memory']

/** The entry a finished `save_memory` call wrote, or null when its result names none. */
export function savedMemory(message: ToolMessageContent): SavedMemory | null {
    const text = message.actionResult?.text
    if (message.toolUse.name !== SAVE_MEMORY_TOOL_NAME || !text) return null
    try {
        const parsed = savedSchema.safeParse(JSON.parse(text))
        return parsed.success ? parsed.data.memory : null
    } catch {
        return null
    }
}

const deletedSchema = z.object({ status: z.literal('deleted') })

function memoryDeleted(message: ToolMessageContent): boolean {
    const text = message.actionResult?.text
    if (!text) return false
    try {
        return deletedSchema.safeParse(JSON.parse(text)).success
    } catch {
        return false
    }
}

/**
 * A memory write the conversation notes with one line: one still running, or one
 * whose result confirms it. Anything else stays in the work log.
 */
export function isMemoryWrite(message: ToolMessageContent): boolean {
    const name = message.toolUse.name
    if (name !== SAVE_MEMORY_TOOL_NAME && name !== DELETE_MEMORY_TOOL_NAME) return false
    if (message.status !== 'completed') return message.status === 'running'
    return name === SAVE_MEMORY_TOOL_NAME ? savedMemory(message) !== null : memoryDeleted(message)
}
