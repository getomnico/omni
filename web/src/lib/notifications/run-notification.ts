import type { ChatRunFinished, ChatRunOutcome } from '$lib/types/chat-activity'

export interface RunNotification {
    chatId: string
    title: string
    body: string
}

const BODIES: Record<Exclude<ChatRunOutcome, 'stopped'>, string> = {
    completed: 'Omni finished its response.',
    failed: "Omni couldn't finish its response.",
    needs_input: 'Omni needs your input to continue.',
}

/** What to say about a finished run. Null for a run the user stopped themselves. */
export function runNotification(run: ChatRunFinished): RunNotification | null {
    if (run.outcome === 'stopped') return null
    return {
        chatId: run.chatId,
        title: run.title.trim() || 'New chat',
        body: BODIES[run.outcome],
    }
}
