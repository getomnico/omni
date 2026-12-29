import { json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import { enforceLimit, LIMITS } from '$lib/server/limits.js'
import { chatMessageRepository, chatRepository } from '$lib/server/db/chats.js'
import type { MessageParam, ToolResultBlockParam } from '@anthropic-ai/sdk/resources/messages.js'
import { toolApprovalRepository } from '$lib/server/db/tool-approvals.js'
import { emitRequestEvent } from '$lib/server/extensions/events'
import { ASK_USER_TOOL_NAME, parseQuestionAnswer } from '$lib/types/question.js'
import { chatLocalFolderRepository } from '$lib/server/db/chatLocalFolders'

// Local tools that change files on the user's device.
const LOCAL_EDIT_TOOLS = new Set(['local_edit_file', 'local_write_file'])

type ActiveToolCallContext = {
    toolCallIds: Set<string>
    parentMessageIdsByToolCallId: Map<string, string>
}

async function activeToolCallContext(chatId: string): Promise<ActiveToolCallContext> {
    const messages = await chatMessageRepository.getActivePath(chatId)
    const toolCallIds = new Set<string>()
    const parentMessageIdsByToolCallId = new Map<string, string>()
    for (const message of messages) {
        const content = message.message.content
        if (!Array.isArray(content)) continue
        for (const block of content) {
            if (block.type === 'tool_use') {
                toolCallIds.add(block.id)
                parentMessageIdsByToolCallId.set(block.id, message.id)
            }
        }
    }
    return { toolCallIds, parentMessageIdsByToolCallId }
}

export const POST: RequestHandler = async (event) => {
    const { params, locals, request } = event
    const logger = locals.logger.child('chat-approve')

    const chatId = params.chatId
    if (!chatId) {
        return json({ error: 'chatId parameter is required' }, { status: 400 })
    }

    const chat = await chatRepository.get(chatId)
    if (!chat) {
        return json({ error: 'Chat not found' }, { status: 404 })
    }

    // Validate user owns the chat
    if (chat.userId !== locals.user.id) {
        return json({ error: 'Forbidden' }, { status: 403 })
    }

    const limited = await enforceLimit(LIMITS.chatPerMinute, locals.user.id)
    if (limited) return limited

    try {
        const body = await request.json()
        const { approvalId, approvalIds, decision, allowEditsForChat, answer } = body as {
            approvalId?: string
            approvalIds?: string[]
            decision: 'approved' | 'denied'
            allowEditsForChat?: boolean
            answer?: unknown
        }
        const ids = approvalIds ?? (approvalId ? [approvalId] : [])

        if (ids.length === 0 || !decision) {
            return json(
                { error: 'approvalId/approvalIds and decision are required' },
                { status: 400 },
            )
        }

        if (decision !== 'approved' && decision !== 'denied') {
            return json({ error: 'decision must be "approved" or "denied"' }, { status: 400 })
        }
        if (allowEditsForChat !== undefined && typeof allowEditsForChat !== 'boolean') {
            return json({ error: 'allowEditsForChat must be a boolean' }, { status: 400 })
        }
        if (allowEditsForChat && decision !== 'approved') {
            return json({ error: 'allowEditsForChat needs an approval' }, { status: 400 })
        }

        const approvals = []
        for (const id of ids) {
            const approval = await toolApprovalRepository.getWithContext(id)
            if (!approval) {
                return json({ error: `Approval ${id} not found` }, { status: 404 })
            }
            if (approval.chatId !== chatId || approval.userId !== locals.user.id) {
                return json({ error: 'Forbidden' }, { status: 403 })
            }
            approvals.push(approval)
        }

        const isQuestion = approvals.every((approval) => approval.toolName === ASK_USER_TOOL_NAME)
        const questionAnswer = parseQuestionAnswer(answer)
        if (decision === 'approved' && approvals.some((a) => a.toolName === ASK_USER_TOOL_NAME)) {
            if (approvals.length !== 1 || !isQuestion || !questionAnswer) {
                return json(
                    { error: 'A question is answered on its own, with a non-empty answer' },
                    { status: 400 },
                )
            }
        }

        const { toolCallIds, parentMessageIdsByToolCallId } = await activeToolCallContext(chatId)
        const staleApproval = approvals.find(
            (approval) =>
                approval.chatToolCallId === null || !toolCallIds.has(approval.chatToolCallId),
        )
        if (staleApproval) {
            return json(
                { error: 'Approval is no longer on the active chat branch' },
                { status: 409 },
            )
        }

        const localEditApproval = allowEditsForChat
            ? approvals.find((approval) => LOCAL_EDIT_TOOLS.has(approval.toolName))
            : undefined
        if (allowEditsForChat && !localEditApproval) {
            return json(
                { error: 'allowEditsForChat applies only to local file edits' },
                { status: 400 },
            )
        }

        // A sub-agent's denial is applied inside the sub-agent when its
        // `delegate` call runs again, so only the chat's own calls get a
        // denial result here.
        const chatApprovals = approvals.filter((approval) => approval.agentRunId === null)

        let denialMessageId: string | null = null
        if (decision === 'denied' && chatApprovals.length > 0) {
            const parentMessageIds = new Set(
                chatApprovals.map((approval) =>
                    approval.toolCallId
                        ? parentMessageIdsByToolCallId.get(approval.toolCallId)
                        : undefined,
                ),
            )
            parentMessageIds.delete(undefined)
            if (parentMessageIds.size !== 1) {
                return json(
                    { error: 'Cannot deny approvals from multiple assistant turns at once' },
                    { status: 409 },
                )
            }

            const denialResults: ToolResultBlockParam[] = chatApprovals.map((approval) => ({
                type: 'tool_result',
                tool_use_id: approval.toolCallId!,
                content: [
                    {
                        type: 'text',
                        text:
                            approval.toolName === ASK_USER_TOOL_NAME
                                ? 'The user skipped the question without answering.'
                                : 'The user denied approval for this tool call.',
                    },
                ],
                is_error: true,
            }))
            const denialMessage: MessageParam = {
                role: 'user',
                content: denialResults,
            }
            const savedDenialMessage = await chatMessageRepository.create(
                chatId,
                denialMessage,
                [...parentMessageIds][0],
            )
            denialMessageId = savedDenialMessage.id
        }

        const resolvedApprovals = await toolApprovalRepository.resolveMany(
            ids,
            decision,
            locals.user.id,
            decision === 'approved' && questionAnswer ? questionAnswer : undefined,
        )

        if (localEditApproval) {
            await chatLocalFolderRepository.allowEdits(chatId, localEditApproval.id)
        }

        logger.info('Tool approval resolved', {
            chatId,
            approvalIds: ids,
            decision,
            toolNames: approvals.map((approval) => approval.toolName),
            denialMessageId,
            allowEditsForChat: localEditApproval !== undefined,
        })

        // Only where the stored decision changed, so a resubmitted request emits nothing.
        const resolvedIds = new Set(resolvedApprovals.map((approval) => approval.id))
        const decided = new Map(
            approvals
                .filter(
                    (approval) =>
                        resolvedIds.has(approval.id) &&
                        approval.status !== decision &&
                        approval.approvalType === 'approval' &&
                        approval.toolName !== ASK_USER_TOOL_NAME,
                )
                .map((approval) => [approval.id, approval]),
        )
        await Promise.all(
            [...decided.values()].map((approval) =>
                emitRequestEvent(event, 'toolApproval.decided', {
                    chatId,
                    approvalId: approval.id,
                    toolName: approval.toolName,
                    decision,
                    subagentRunId: approval.agentRunId,
                }),
            ),
        )

        return json({
            status: decision,
            approvalId: ids[0],
            approvalIds: resolvedApprovals.map((approval) => approval.id),
            denialMessageId,
        })
    } catch (error) {
        logger.error('Error processing tool approval', error, { chatId })
        return json(
            {
                error: 'Failed to process approval',
                details: error instanceof Error ? error.message : 'Unknown error',
            },
            { status: 500 },
        )
    }
}
