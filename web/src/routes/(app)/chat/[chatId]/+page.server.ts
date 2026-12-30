import { chatRepository, chatMessageRepository } from '$lib/server/db/chats.js'
import { getModel, listAllActiveModels } from '$lib/server/db/model-providers.js'
import { fetchAIModels, modelRouting } from '$lib/server/ai-models.js'
import { AUTO_MODEL_ID, imageSupportFor, type ImageSupport } from '$lib/model-selection.js'
import { getAgent } from '$lib/server/db/agents.js'
import { getRunOfChat } from '$lib/server/db/scheduled-tasks.js'
import { toolApprovalRepository } from '$lib/server/db/tool-approvals.js'
import { skipApprovalsEnabled } from '$lib/server/db/configuration.js'
import { ProjectRepository } from '$lib/server/db/projects.js'
import { SourcesRepository } from '$lib/server/repositories/sources.js'
import { serverExtensions } from '$lib/server/extensions/registry.js'
import { loadChatPageExtensionData } from '$lib/server/extensions/chat-page.js'
import { chatDisplayTitle } from '$lib/utils/chat-title.js'
import { getUnreadAfter } from '$lib/server/chat-events.js'
import { error, redirect } from '@sveltejs/kit'
import type { ChatMessage } from '$lib/server/db/schema.js'

function collectActiveUnansweredToolCallIds(messages: ChatMessage[]): Set<string> {
    const toolCallIds = new Set<string>()
    const answeredIds = new Set<string>()
    for (const msg of messages) {
        const content = msg.message.content
        if (!Array.isArray(content)) continue
        for (const block of content) {
            if (block.type === 'tool_use') {
                toolCallIds.add(block.id)
            } else if (block.type === 'tool_result') {
                answeredIds.add(block.tool_use_id)
            }
        }
    }
    return new Set([...toolCallIds].filter((toolCallId) => !answeredIds.has(toolCallId)))
}

type OmniUploadSource = {
    type: 'omni_upload'
    upload_id: string
}

function isOmniUploadSource(source: unknown): source is OmniUploadSource {
    if (typeof source !== 'object' || source === null) return false

    const candidate = source as Record<string, unknown>
    return candidate.type === 'omni_upload' && typeof candidate.upload_id === 'string'
}

function collectUploadIds(messages: ChatMessage[]): Set<string> {
    const ids = new Set<string>()
    for (const msg of messages) {
        const content = msg.message.content
        if (typeof content === 'string') continue
        for (const block of content) {
            const source: unknown = 'source' in block ? block.source : null
            if (
                (block.type === 'document' || block.type === 'image') &&
                isOmniUploadSource(source)
            ) {
                ids.add(source.upload_id)
            }
        }
    }
    return ids
}

async function resolveUploads(
    ids: Iterable<string>,
    fetch: typeof globalThis.fetch,
): Promise<{ filenames: Record<string, string>; contentTypes: Record<string, string> }> {
    const filenames: Record<string, string> = {}
    const contentTypes: Record<string, string> = {}
    const lookups = Array.from(ids).map(async (id) => {
        try {
            const resp = await fetch(`/api/uploads/${id}`)
            if (!resp.ok) return
            const upload = (await resp.json()) as { filename: string; contentType: string }
            filenames[id] = upload.filename
            contentTypes[id] = upload.contentType
        } catch {
            // Swallow — unresolved IDs fall back client-side.
        }
    })
    await Promise.all(lookups)
    return { filenames, contentTypes }
}

export const load = async ({ params, locals, fetch, depends, url }) => {
    // The layout's own redirect doesn't run again on a client-side navigation between chats.
    if (!locals.user?.id) {
        redirect(302, `/login?redirect_to=${encodeURIComponent(url.pathname)}`)
    }

    const chat = await chatRepository.get(params.chatId)
    if (!chat) {
        error(404, 'Chat not found')
    }

    if (chat.userId !== locals.user.id) {
        error(403, 'Forbidden')
    }

    depends(`app:chat:${params.chatId}`)

    let agent: { id: string; name: string; agentType: string } | null = null
    if (chat.agentId) {
        const agentRecord = await getAgent(chat.agentId)
        if (!agentRecord) {
            error(404, 'Chat agent not found')
        }
        if (agentRecord.agentType === 'org' && locals.user.role !== 'admin') {
            error(403, 'Admin access required')
        }
        if (agentRecord.agentType === 'user' && agentRecord.userId !== locals.user.id) {
            error(403, 'Forbidden')
        }
        agent = { id: agentRecord.id, name: agentRecord.name, agentType: agentRecord.agentType }
    }

    const scheduledRun = chat.scheduledRunId ? await getRunOfChat(chat.id) : null
    const messages = await chatMessageRepository.getByChatId(chat.id)
    const extensionsPromise = loadChatPageExtensionData(
        serverExtensions,
        { chatId: chat.id, userId: locals.user.id, messageIds: messages.map((m) => m.id) },
        locals.logger,
    )
    const imageSupportPromise = resolveImageSupport(chat.modelId, chat.agentId).catch(
        (err: unknown) => {
            // Unknown support lets images through; the AI service still checks them.
            locals.logger.warn('Failed to resolve image support for chat', err)
            return null
        },
    )

    let modelDisplayName: string | null = null
    if (chat.modelId) {
        const model = await getModel(chat.modelId)
        if (model) {
            modelDisplayName = model.displayName
        }
    }

    const uploadIds = collectUploadIds(messages)
    const { filenames: uploadFilenames, contentTypes: uploadContentTypes } = await resolveUploads(
        uploadIds,
        fetch,
    )
    const projects = await new ProjectRepository().getByUserId(locals.user.id)
    const unreadAfterId = await getUnreadAfter(locals.user.id, chat.id)
    const activePathMessages = await chatMessageRepository.getActivePath(chat.id)
    const activePathToolCallIds = collectActiveUnansweredToolCallIds(activePathMessages)
    const allPendingApprovals = await toolApprovalRepository.getPendingForChatAll(
        chat.id,
        'approval',
    )
    const resumableOAuth = await toolApprovalRepository.getForChatAll(
        chat.id,
        ['pending', 'approved'],
        'oauth',
    )
    const needsSourceVisibility =
        allPendingApprovals.some((approval) => approval.sourceId !== null) ||
        resumableOAuth.length > 0
    const visibleSourceIds = new Set(
        needsSourceVisibility
            ? (await new SourcesRepository().getVisibleActiveForUser(locals.user.id)).map(
                  (source) => source.id,
              )
            : [],
    )
    const pendingApprovals = allPendingApprovals.filter(
        (approval) =>
            approval.chatToolCallId !== null &&
            activePathToolCallIds.has(approval.chatToolCallId) &&
            (approval.sourceId === null || visibleSourceIds.has(approval.sourceId)),
    )
    const activeOAuth = resumableOAuth.filter(
        (approval) =>
            approval.chatToolCallId !== null &&
            activePathToolCallIds.has(approval.chatToolCallId) &&
            approval.sourceId !== null &&
            visibleSourceIds.has(approval.sourceId),
    )
    // Only the chat's own tool calls: a sub-agent's approval points at its delegate call.
    const deniedApprovals = (
        await toolApprovalRepository.getForChatAll(chat.id, ['denied'], 'approval')
    ).flatMap((approval) =>
        approval.agentRunId === null && approval.toolCallId !== null
            ? [{ toolCallId: approval.toolCallId, approvalId: approval.id }]
            : [],
    )
    const automaticApprovals = (await toolApprovalRepository.getAutomaticForChat(chat.id)).filter(
        ({ agentRunId }) => agentRunId === null,
    )
    const pendingOAuth = activeOAuth.find((approval) => approval.status === 'pending') ?? null
    const approvedOAuth = activeOAuth.find((approval) => approval.status === 'approved') ?? null

    const firstUserText =
        messages.find((message) => message.message.role === 'user')?.contentText ?? null

    return {
        unreadAfterId,
        user: locals.user!,
        chat: { ...chat, title: chatDisplayTitle(chat.title, firstUserText) },
        messages,
        modelDisplayName,
        imageSupport: await imageSupportPromise,
        agent,
        scheduledRun,
        uploadFilenames,
        uploadContentTypes,
        pendingApprovals,
        deniedApprovals,
        automaticApprovals,
        skipApprovalsEnabled: await skipApprovalsEnabled(),
        pendingOAuth,
        approvedOAuth,
        projects,
        extensions: await extensionsPromise,
    }
}

/**
 * Whether the composer may attach images: the chat's model reads them, or the
 * chat has no model yet and Auto will route its first message to one that does.
 */
async function resolveImageSupport(
    modelId: string | null,
    agentId: string | null,
): Promise<ImageSupport> {
    if (agentId !== null) return null
    const aiModels = await fetchAIModels()
    if (modelId !== null) return aiModels.get(modelId)?.supportsVision ?? null
    const models = (await listAllActiveModels()).map((m) => ({
        id: m.id,
        displayName: m.displayName,
        routing: modelRouting(aiModels, m.id),
        supportsVision: aiModels.get(m.id)?.supportsVision ?? null,
    }))
    return imageSupportFor(models, AUTO_MODEL_ID)
}
