import { json } from '@sveltejs/kit'
import { z } from 'zod'
import type { RequestHandler } from './$types.js'
import { chatRepository } from '$lib/server/db/chats'
import { ProjectRepository } from '$lib/server/db/projects.js'
import { emitRequestEvent } from '$lib/server/extensions/events'
import { skipApprovalsEnabled } from '$lib/server/db/configuration'
import { APPROVAL_MODES } from '$lib/types/approvals'

const approvalModeSchema = z.enum(APPROVAL_MODES)

export const GET: RequestHandler = async ({ params, locals }) => {
    const logger = locals.logger.child('chat')

    const chatId = params.chatId
    if (!chatId) {
        logger.warn('Missing chatId parameter in chat details request')
        return json({ error: 'chatId parameter is required' }, { status: 400 })
    }
    if (!locals.user?.id) {
        return json({ error: 'User not authenticated' }, { status: 401 })
    }

    logger.debug('Fetching chat details', { chatId })

    try {
        const chat = await chatRepository.get(chatId)

        if (!chat) {
            logger.warn('Chat not found', { chatId })
            return json({ error: 'Chat not found' }, { status: 404 })
        }
        if (chat.userId !== locals.user.id) {
            return json({ error: 'Forbidden' }, { status: 403 })
        }

        logger.info('Chat details retrieved successfully', { chatId })

        // Convert to match AI service response format
        const chatDetails = {
            id: chat.id,
            user_id: chat.userId,
            title: chat.title,
            created_at: chat.createdAt,
            updated_at: chat.updatedAt,
        }

        return json(chatDetails, { status: 200 })
    } catch (error) {
        logger.error('Error fetching chat details', error, { chatId })
        return json(
            {
                error: 'Failed to fetch chat details',
                details: error instanceof Error ? error.message : 'Unknown error',
            },
            { status: 500 },
        )
    }
}

export const PATCH: RequestHandler = async ({ params, locals, request }) => {
    const logger = locals.logger.child('chat')
    const chatId = params.chatId

    if (!chatId) {
        return json({ error: 'chatId parameter is required' }, { status: 400 })
    }
    if (!locals.user?.id) {
        return json({ error: 'User not authenticated' }, { status: 401 })
    }

    const chat = await chatRepository.get(chatId)
    if (!chat) {
        return json({ error: 'Chat not found' }, { status: 404 })
    }
    if (chat.userId !== locals.user.id) {
        return json({ error: 'Forbidden' }, { status: 403 })
    }

    try {
        const body = await request.json()
        let updatedChat = chat

        if (typeof body.title === 'string') {
            const result = await chatRepository.updateTitle(chatId, body.title)
            if (result) updatedChat = result
        }

        if (typeof body.isStarred === 'boolean') {
            const result = await chatRepository.toggleStar(chatId, body.isStarred)
            if (result) updatedChat = result
        }

        if (body.approvalMode !== undefined) {
            const mode = approvalModeSchema.safeParse(body.approvalMode)
            if (!mode.success) {
                return json({ error: 'Invalid approvalMode' }, { status: 400 })
            }
            if (mode.data === 'auto' && !(await skipApprovalsEnabled())) {
                return json({ error: 'Your admin has turned off auto-approve' }, { status: 403 })
            }
            const result = await chatRepository.setApprovalMode(chatId, mode.data)
            if (result) updatedChat = result
        }

        if (body.projectId !== undefined) {
            if (body.projectId !== null && typeof body.projectId !== 'string') {
                return json({ error: 'Invalid projectId' }, { status: 400 })
            }
            if (body.projectId !== null) {
                const project = await new ProjectRepository().get(body.projectId)
                if (!project || project.userId !== locals.user.id) {
                    return json({ error: 'Project not found' }, { status: 404 })
                }
            }
            const result = await chatRepository.moveChatToProject(chatId, body.projectId)
            if (result) updatedChat = result
        }

        logger.info('Chat updated', { chatId })
        return json(updatedChat)
    } catch (error) {
        logger.error('Error updating chat', error, { chatId })
        return json(
            {
                error: 'Failed to update chat',
                details: error instanceof Error ? error.message : 'Unknown error',
            },
            { status: 500 },
        )
    }
}

export const DELETE: RequestHandler = async (event) => {
    const { params, locals } = event
    const logger = locals.logger.child('chat')
    const chatId = params.chatId

    if (!chatId) {
        return json({ error: 'chatId parameter is required' }, { status: 400 })
    }

    const chat = await chatRepository.get(chatId)
    if (!chat) {
        return json({ error: 'Chat not found' }, { status: 404 })
    }
    if (chat.userId !== locals.user.id) {
        return json({ error: 'Forbidden' }, { status: 403 })
    }

    try {
        const deleted = await chatRepository.delete(chatId)
        logger.info('Chat deleted', { chatId })
        // False when it was already deleted, which `get` above doesn't filter out.
        if (deleted) await emitRequestEvent(event, 'chat.deleted', { chatId })
        return new Response(null, { status: 204 })
    } catch (error) {
        logger.error('Error deleting chat', error, { chatId })
        return json(
            {
                error: 'Failed to delete chat',
                details: error instanceof Error ? error.message : 'Unknown error',
            },
            { status: 500 },
        )
    }
}
