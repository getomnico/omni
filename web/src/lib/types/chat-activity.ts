import { z } from 'zod'

export const chatRunOutcomeSchema = z.enum(['completed', 'needs_input', 'failed', 'stopped'])

export const chatActivitySnapshotSchema = z.object({
    running: z.array(z.string()),
    unread: z.array(z.string()),
    waiting: z.array(z.string()),
})

export const chatRunFinishedSchema = z.object({
    chatId: z.string(),
    title: z.string(),
    outcome: chatRunOutcomeSchema,
})

export type ChatActivitySnapshot = z.infer<typeof chatActivitySnapshotSchema>
export type ChatRunFinished = z.infer<typeof chatRunFinishedSchema>
