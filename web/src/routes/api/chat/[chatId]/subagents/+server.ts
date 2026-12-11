import { json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import { chatRepository } from '$lib/server/db/chats.js'
import { subagentRunRepository } from '$lib/server/db/subagent-runs.js'

export const GET: RequestHandler = async ({ params, locals }) => {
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

    return json({ runs: await subagentRunRepository.listForChat(chat.id) })
}
