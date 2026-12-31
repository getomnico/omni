import { SvelteMap, SvelteSet } from 'svelte/reactivity'
import {
    chatActivitySnapshotSchema,
    chatRunFinishedSchema,
    type ChatRunFinished,
} from '$lib/types/chat-activity'

const RETRY_MS = 10_000

function replace(target: SvelteSet<string>, ids: string[]) {
    const next = new Set(ids)
    for (const id of target) if (!next.has(id)) target.delete(id)
    for (const id of next) target.add(id)
}

/** Which of the user's chats are running, waiting on them or unread, kept live. */
class ChatActivity {
    readonly running = new SvelteSet<string>()
    readonly unread = new SvelteSet<string>()
    readonly waiting = new SvelteSet<string>()

    /** Runs of scheduled tasks that are unread or waiting: chat id to task id. */
    readonly scheduled = new SvelteMap<string, string>()

    #scheduledTasksListeners = new Set<() => void>()
    #runFinishedListeners = new Set<(run: ChatRunFinished) => void>()

    onRunFinished(listener: (run: ChatRunFinished) => void): () => void {
        this.#runFinishedListeners.add(listener)
        return () => this.#runFinishedListeners.delete(listener)
    }

    /** Calls back when a scheduled task or one of its runs changed. */
    onScheduledTasksChanged(listener: () => void): () => void {
        this.#scheduledTasksListeners.add(listener)
        return () => this.#scheduledTasksListeners.delete(listener)
    }

    connect(): () => void {
        let source: EventSource
        let retry: ReturnType<typeof setTimeout> | undefined

        const open = () => {
            source = new EventSource('/api/chat/events')
            source.addEventListener('snapshot', (event) => {
                const snapshot = chatActivitySnapshotSchema.parse(JSON.parse(event.data))
                replace(this.running, snapshot.running)
                replace(this.unread, snapshot.unread)
                replace(this.waiting, snapshot.waiting)
                const scheduled = new Map(snapshot.scheduled.map((s) => [s.chatId, s.taskId]))
                for (const id of this.scheduled.keys()) {
                    if (!scheduled.has(id)) this.scheduled.delete(id)
                }
                for (const [id, taskId] of scheduled) this.scheduled.set(id, taskId)
            })
            source.addEventListener('run_finished', (event) => {
                const run = chatRunFinishedSchema.parse(JSON.parse(event.data))
                for (const listener of this.#runFinishedListeners) listener(run)
            })
            source.addEventListener('scheduled_tasks_changed', () => {
                for (const listener of this.#scheduledTasksListeners) listener()
            })
            source.addEventListener('error', () => {
                // EventSource gives up for good on an error response, such as during a deploy.
                if (source.readyState === EventSource.CLOSED) retry = setTimeout(open, RETRY_MS)
            })
        }
        open()

        return () => {
            clearTimeout(retry)
            source.close()
        }
    }

    /** Runs of scheduled tasks the user hasn't opened yet or has to answer. */
    scheduledNeedingAttention(openChatId: string | undefined): string[] {
        return [...this.scheduled.keys()].filter(
            (id) => this.waiting.has(id) || (this.unread.has(id) && id !== openChatId),
        )
    }

    hasUnreadRun(taskId: string): boolean {
        return [...this.scheduled].some(([id, task]) => task === taskId && this.unread.has(id))
    }

    async markRead(chatId: string): Promise<void> {
        this.unread.delete(chatId)
        // keepalive lets the request finish when the page is being closed.
        const response = await fetch(`/api/chat/${chatId}/read`, {
            method: 'POST',
            keepalive: true,
        })
        if (!response.ok) console.warn(`Failed to mark chat read: ${response.status}`)
    }
}

export const chatActivity = new ChatActivity()
