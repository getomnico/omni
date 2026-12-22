import { json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import { chatRepository } from '$lib/server/db/chats.js'
import { getRunningChatIds } from '$lib/server/ai-stream-status.js'
import { publishChatRead } from '$lib/server/chat-events.js'

export const POST: RequestHandler = async ({ params, locals }) => {
    if (!locals.user?.id) {
        return json({ error: 'User not authenticated' }, { status: 401 })
    }

    const chat = await chatRepository.get(params.chatId)
    if (!chat) {
        return json({ error: 'Chat not found' }, { status: 404 })
    }
    if (chat.userId !== locals.user.id) {
        return json({ error: 'Forbidden' }, { status: 403 })
    }

    const running = await getRunningChatIds(locals.user.id)
        .then((ids) => ids.includes(chat.id))
        .catch((error) => {
            locals.logger.child('chat').warn('Failed to fetch running chats', error)
            return false
        })
    if (await chatRepository.markRead(chat.id, { running })) {
        await publishChatRead(locals.user.id, chat.id)
    }
    return new Response(null, { status: 204 })
}
