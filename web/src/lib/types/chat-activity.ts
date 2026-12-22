export type ChatRunOutcome = 'completed' | 'needs_input' | 'failed' | 'stopped'

export type ChatActivitySnapshot = {
    running: string[]
    unread: string[]
}

export type ChatRunFinished = {
    chatId: string
    title: string
    outcome: ChatRunOutcome
}
