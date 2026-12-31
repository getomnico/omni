import { serviceFetch } from '$lib/server/service-secret'
import { env } from '$env/dynamic/private'
import { z } from 'zod'
import type { StreamStatus } from '$lib/types/stream-status'

export async function getChatStreamStatus(chatId: string): Promise<StreamStatus> {
    const response = await serviceFetch(`${env.AI_SERVICE_URL}/chat/${chatId}/stream/status`)
    if (!response.ok) {
        throw new Error(`AI stream status failed with status ${response.status}`)
    }

    const status = (await response.json()) as {
        running?: boolean
        resumable?: boolean
        pending_approval?: boolean
        pending_oauth?: boolean
        pending_steering?: boolean
    }
    const running = status.running === true
    const resumable = status.resumable === true
    const pendingApproval = status.pending_approval === true
    const pendingOAuth = status.pending_oauth === true
    const pendingSteering = status.pending_steering === true

    return {
        running,
        resumable,
        pendingApproval,
        pendingOAuth,
        pendingSteering,
    }
}

const runningChatsSchema = z.object({ chat_ids: z.array(z.string()) })

export async function getRunningChatIds(userId: string): Promise<string[]> {
    const response = await serviceFetch(`${env.AI_SERVICE_URL}/users/${userId}/running-chats`)
    if (!response.ok) {
        throw new Error(`AI running chats failed with status ${response.status}`)
    }
    return runningChatsSchema.parse(await response.json()).chat_ids
}
