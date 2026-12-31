import { json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import { chatRepository } from '$lib/server/db/chats.js'
import { getRunningChatIds } from '$lib/server/ai-stream-status.js'
import {
    getUnreadChatIds,
    getWaitingChatIds,
    subscribeChatEvents,
    type ChatEvent,
} from '$lib/server/chat-events.js'
import { findScheduledChats } from '$lib/server/db/scheduled-tasks.js'
import { chatDisplayTitle } from '$lib/utils/chat-title.js'
import type { ChatActivitySnapshot, ChatRunFinished } from '$lib/types/chat-activity.js'

// Heals anything missed: a lost Redis message, or a run whose worker died
// without announcing its end.
const SNAPSHOT_INTERVAL_MS = 30_000
// The session is only checked on connect, so make the browser reconnect.
const MAX_STREAM_MS = 10 * 60_000

export const GET: RequestHandler = async ({ locals }) => {
    if (!locals.user?.id) {
        return json({ error: 'User not authenticated' }, { status: 401 })
    }
    const userId = locals.user.id
    const logger = locals.logger.child('chat')
    const encoder = new TextEncoder()
    let close = async () => {}

    const stream = new ReadableStream({
        async start(controller) {
            let closed = false
            let unsubscribe: (() => Promise<void>) | null = null
            let interval: ReturnType<typeof setInterval> | null = null
            let lifetime: ReturnType<typeof setTimeout> | null = null
            // Sends go through one chain so an older snapshot can't overtake a newer one.
            let queue = Promise.resolve()
            let snapshotQueued = false

            const send = (
                event: string,
                data: ChatActivitySnapshot | ChatRunFinished | Record<string, never>,
            ) => {
                if (closed) return
                controller.enqueue(
                    encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`),
                )
            }
            const enqueue = (task: () => Promise<void>) => {
                queue = queue.then(task).catch((error) => {
                    logger.warn('Failed to send chat activity', error)
                })
            }
            const queueSnapshot = () => {
                if (snapshotQueued) return
                snapshotQueued = true
                enqueue(async () => {
                    snapshotQueued = false
                    const [running, unread, waiting] = await Promise.all([
                        getRunningChatIds(userId).catch((error) => {
                            logger.warn('Failed to fetch running chats', error)
                            return null
                        }),
                        getUnreadChatIds(userId),
                        getWaitingChatIds(userId),
                    ])
                    const scheduled = await findScheduledChats(userId, [...unread, ...waiting])
                    // Without the running list, say nothing rather than clear the spinners.
                    if (running) send('snapshot', { running, unread, waiting, scheduled })
                })
            }
            const handleEvent = (event: ChatEvent) => {
                if (event.type === 'run_finished') {
                    enqueue(async () => {
                        const chat = await chatRepository.getSummary(userId, event.chatId)
                        if (!chat) return
                        send('run_finished', {
                            chatId: chat.id,
                            title: chatDisplayTitle(chat.title, chat.firstUserText),
                            outcome: event.outcome,
                        })
                    })
                }
                if (event.type === 'scheduled_tasks_changed') {
                    enqueue(async () => send('scheduled_tasks_changed', {}))
                }
                queueSnapshot()
            }

            close = async () => {
                if (closed) return
                closed = true
                if (interval) clearInterval(interval)
                if (lifetime) clearTimeout(lifetime)
                await unsubscribe?.()
            }

            unsubscribe = await subscribeChatEvents(userId, handleEvent)
            if (closed) {
                await unsubscribe()
                return
            }
            interval = setInterval(queueSnapshot, SNAPSHOT_INTERVAL_MS)
            lifetime = setTimeout(() => {
                void close()
                controller.close()
            }, MAX_STREAM_MS)
            queueSnapshot()
        },
        cancel() {
            return close()
        },
    })

    return new Response(stream, {
        headers: {
            'Content-Type': 'text/event-stream',
            'Cache-Control': 'no-cache',
            Connection: 'keep-alive',
        },
    })
}
