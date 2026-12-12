import { json } from '@sveltejs/kit'
import { chatRepository } from '$lib/server/db/chats.js'
import { chatLocalFolderRepository } from '$lib/server/db/chatLocalFolders'
import { attachChatFolder, getChatFolder } from '$lib/server/localFolders'
import type { RequestHandler } from './$types.js'

interface AttachRequest {
    deviceId: string
    rootId: string
}

function parseAttachRequest(body: unknown): AttachRequest | null {
    if (typeof body !== 'object' || body === null) return null
    const { deviceId, rootId } = body as Record<string, unknown>
    if (typeof deviceId !== 'string' || typeof rootId !== 'string') return null
    return { deviceId, rootId }
}

async function ownedChat(chatId: string, userId: string | undefined) {
    if (!userId) return { error: json({ error: 'Unauthorized' }, { status: 401 }) }
    const chat = await chatRepository.get(chatId)
    if (!chat) return { error: json({ error: 'Chat not found' }, { status: 404 }) }
    if (chat.userId !== userId) return { error: json({ error: 'Forbidden' }, { status: 403 }) }
    return { chat }
}

export const GET: RequestHandler = async ({ params, locals }) => {
    const { error } = await ownedChat(params.chatId, locals.user?.id)
    if (error) return error
    return json({ folder: await getChatFolder(params.chatId) })
}

export const PUT: RequestHandler = async ({ params, locals, request }) => {
    const { error } = await ownedChat(params.chatId, locals.user?.id)
    if (error) return error

    let body: unknown
    try {
        body = await request.json()
    } catch {
        return json({ error: 'Body must be JSON' }, { status: 400 })
    }
    const parsed = parseAttachRequest(body)
    if (!parsed) {
        return json({ error: 'deviceId and rootId are required' }, { status: 400 })
    }

    const outcome = await attachChatFolder(
        locals.user!.id,
        params.chatId,
        parsed.deviceId,
        parsed.rootId,
    )
    if (!outcome.ok) {
        return json({ error: outcome.error }, { status: outcome.status })
    }
    return json({ folder: outcome.folder })
}

export const DELETE: RequestHandler = async ({ params, locals }) => {
    const { error } = await ownedChat(params.chatId, locals.user?.id)
    if (error) return error
    await chatLocalFolderRepository.detach(params.chatId)
    return new Response(null, { status: 204 })
}
