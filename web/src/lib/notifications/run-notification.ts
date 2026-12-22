/** `needs_input` is a run paused on an approval or a question. */
export type RunOutcome = 'completed' | 'failed' | 'stopped' | 'needs_input'

export interface FinishedRun {
    chatId: string
    title: string | null
    outcome: RunOutcome
}

export interface RunNotification {
    chatId: string
    title: string
    body: string
}

const BODIES: Record<Exclude<RunOutcome, 'stopped'>, string> = {
    completed: 'Omni finished its response.',
    failed: "Omni couldn't finish its response.",
    needs_input: 'Omni needs your input to continue.',
}

/** What to say about a finished run. Null for a run the user stopped themselves. */
export function runNotification(run: FinishedRun): RunNotification | null {
    if (run.outcome === 'stopped') return null
    return {
        chatId: run.chatId,
        title: run.title?.trim() || 'New chat',
        body: BODIES[run.outcome],
    }
}
