import { json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import {
    chatMessageRepository,
    chatRepository,
    continuationMessageId,
} from '$lib/server/db/chats.js'
import { getAgent } from '$lib/server/db/agents.js'
import { enforceLimit, LIMITS } from '$lib/server/limits.js'

export const POST: RequestHandler = async ({ params, locals, request }) => {
    const chatId = params.chatId
    if (!locals.user?.id) return json({ error: 'User not authenticated' }, { status: 401 })

    const limited = await enforceLimit(LIMITS.chatPerMinute, locals.user.id)
    if (limited) return limited

    const chat = await chatRepository.get(chatId)
    if (!chat) return json({ error: 'Chat not found' }, { status: 404 })
    if (chat.userId !== locals.user.id) return json({ error: 'Forbidden' }, { status: 403 })
    if (chat.agentId) {
        const agent = await getAgent(chat.agentId)
        if (!agent) return json({ error: 'Chat agent not found' }, { status: 404 })
        if (agent.agentType === 'org' && locals.user.role !== 'admin') {
            return json({ error: 'Forbidden' }, { status: 403 })
        }
        if (agent.agentType === 'user' && agent.userId !== locals.user.id) {
            return json({ error: 'Forbidden' }, { status: 403 })
        }
    }

    let payload: unknown
    try {
        payload = await request.json()
    } catch {
        return json({ error: 'Invalid JSON request body' }, { status: 400 })
    }
    if (
        typeof payload !== 'object' ||
        payload === null ||
        !('terminalMessageId' in payload) ||
        typeof payload.terminalMessageId !== 'string'
    ) {
        return json({ error: 'terminalMessageId is required' }, { status: 400 })
    }

    const terminalMessageId = payload.terminalMessageId
    const continuationId = continuationMessageId(terminalMessageId)
    const activePath = await chatMessageRepository.getActivePath(chatId)
    const existingContinuation = activePath.find((message) => message.id === continuationId)
    if (existingContinuation) {
        return json(
            { messageId: existingContinuation.id, text: existingContinuation.contentText },
            { status: 200 },
        )
    }
    const terminalMessage = activePath.at(-1)
    if (terminalMessage?.id !== terminalMessageId || !terminalMessage.error?.kind) {
        return json({ error: 'This turn can no longer be continued' }, { status: 409 })
    }

    const continuedMessage = await chatMessageRepository.continueLimitedTurn(
        chatId,
        terminalMessageId,
        continuationId,
    )
    if (!continuedMessage) {
        return json({ error: 'This turn can no longer be continued' }, { status: 409 })
    }
    return json(
        { messageId: continuedMessage.id, text: continuedMessage.contentText },
        { status: 200 },
    )
}
