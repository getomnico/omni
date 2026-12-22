import { z } from 'zod'
import { chatRunOutcomeSchema } from '$lib/types/chat-activity.js'
import { getRedisClient } from './redis.js'
import { createLogger } from './logger.js'

const logger = createLogger('chat-events')

// Run events are published by omni-ai (services/ai/streaming/activity.py).
const chatEventSchema = z.discriminatedUnion('type', [
    z.object({ type: z.literal('run_started'), chatId: z.string() }),
    z.object({
        type: z.literal('run_finished'),
        chatId: z.string(),
        outcome: chatRunOutcomeSchema,
    }),
    z.object({ type: z.literal('read'), chatId: z.string() }),
])

export type ChatEvent = z.infer<typeof chatEventSchema>

type RedisClient = Awaited<ReturnType<typeof getRedisClient>>

let subscriber: Promise<RedisClient> | null = null

// A Redis connection in subscriber mode can't run other commands, so all open
// event streams share one connection of their own.
function getSubscriber(): Promise<RedisClient> {
    subscriber ??= (async () => {
        const client = (await getRedisClient()).duplicate()
        client.on('error', (err) => logger.error('Redis subscriber error', err))
        await client.connect()
        return client
    })().catch((error) => {
        subscriber = null
        throw error
    })
    return subscriber
}

function channel(userId: string): string {
    return `chat:events:${userId}`
}

export async function subscribeChatEvents(
    userId: string,
    onEvent: (event: ChatEvent) => void,
): Promise<() => Promise<void>> {
    const client = await getSubscriber()
    const listener = (payload: string) => {
        try {
            onEvent(chatEventSchema.parse(JSON.parse(payload)))
        } catch (error) {
            logger.error('Invalid chat event', error as Error)
        }
    }
    await client.subscribe(channel(userId), listener)
    return () => client.unsubscribe(channel(userId), listener)
}

/** Lets the user's other tabs and devices drop the unread indicator. */
export async function publishChatRead(userId: string, chatId: string): Promise<void> {
    const event: ChatEvent = { type: 'read', chatId }
    await (await getRedisClient()).publish(channel(userId), JSON.stringify(event))
}
