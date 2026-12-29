import { json } from '@sveltejs/kit'
import { z } from 'zod'
import type { RequestHandler } from './$types.js'
import { fetchAIModels, isAutoAvailable } from '$lib/server/ai-models'
import { chatRepository } from '$lib/server/db/chats'
import { skipApprovalsEnabled } from '$lib/server/db/configuration'
import { ProjectRepository } from '$lib/server/db/projects.js'
import { emitRequestEvent } from '$lib/server/extensions/events'
import { APPROVAL_MODES } from '$lib/types/approvals'

const createChatSchema = z.object({
    modelId: z.string().nullish(),
    projectId: z.string().nullish(),
    modelSelection: z.enum(['manual', 'auto']).default('manual'),
    approvalMode: z.enum(APPROVAL_MODES).default('ask'),
})

export const POST: RequestHandler = async (event) => {
    const { request, locals } = event
    const logger = locals.logger.child('chat')

    if (!locals.user?.id) {
        logger.warn('Attempted to create chat without valid user')
        return json({ error: 'User not authenticated' }, { status: 401 })
    }

    const userId = locals.user.id

    let rawBody: unknown = {}
    try {
        rawBody = await request.json()
    } catch {
        // No body or invalid JSON is fine: the chat gets the defaults.
    }
    const parsed = createChatSchema.safeParse(rawBody)
    if (!parsed.success) {
        return json({ error: 'Invalid request', details: parsed.error.issues }, { status: 400 })
    }
    const modelId = parsed.data.modelId || undefined
    const projectId = parsed.data.projectId || undefined
    const { modelSelection } = parsed.data

    if (modelSelection === 'auto') {
        if (modelId) {
            return json({ error: 'An Auto chat picks its own model' }, { status: 400 })
        }
        if (!isAutoAvailable(await fetchAIModels())) {
            return json({ error: 'Auto needs at least one rated model' }, { status: 400 })
        }
    }

    if (projectId) {
        const project = await new ProjectRepository().get(projectId)
        if (!project || project.userId !== userId) {
            return json({ error: 'Project not found' }, { status: 404 })
        }
    }

    logger.debug('Creating new chat', { userId, modelId, projectId, modelSelection })

    try {
        // An Auto chat is stored without a model; omni-ai picks one on its first message.
        const approvalMode = (await skipApprovalsEnabled()) ? parsed.data.approvalMode : 'ask'
        const chat = await chatRepository.create(
            userId,
            undefined,
            modelId,
            undefined,
            projectId,
            approvalMode,
        )

        logger.info('Chat created successfully', {
            userId,
            chatId: chat.id,
        })

        await emitRequestEvent(event, 'chat.created', {
            chatId: chat.id,
            projectId: chat.projectId,
            agentId: chat.agentId,
        })

        return json({ chatId: chat.id }, { status: 200 })
    } catch (error) {
        logger.error('Error creating chat', error)
        return json(
            {
                error: 'Failed to create chat',
                details: error instanceof Error ? error.message : 'Unknown error',
            },
            { status: 500 },
        )
    }
}
