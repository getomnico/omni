import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/db/chats.js', () => ({
    chatRepository: { get: vi.fn() },
    chatMessageRepository: { getActivePath: vi.fn(), create: vi.fn() },
}))
vi.mock('$lib/server/db/tool-approvals.js', () => ({
    toolApprovalRepository: { getWithContext: vi.fn(), resolveMany: vi.fn() },
}))

const { POST } = await import('./+server')
const { chatRepository, chatMessageRepository } = await import('$lib/server/db/chats.js')
const { toolApprovalRepository } = await import('$lib/server/db/tool-approvals.js')

const DELEGATE_ID = 'toolu_delegate'

function approval(overrides: Record<string, unknown>) {
    return {
        id: 'approval-1',
        chatId: 'chat-1',
        userId: 'user-1',
        toolName: 'gmail__send_email',
        toolCallId: 'toolu_send',
        agentRunId: 'run-1',
        chatToolCallId: DELEGATE_ID,
        subagentTitle: 'Send',
        ...overrides,
    }
}

function makeEvent(decision: 'approved' | 'denied') {
    const logger = { info: vi.fn(), error: vi.fn() }
    return {
        params: { chatId: 'chat-1' },
        request: new Request('http://localhost/api/chat/chat-1/approve', {
            method: 'POST',
            body: JSON.stringify({ approvalIds: ['approval-1'], decision }),
        }),
        locals: { user: { id: 'user-1' }, logger: { child: () => logger } },
    } as unknown as Parameters<typeof POST>[0]
}

function onActivePath(toolCallId: string) {
    vi.mocked(chatMessageRepository.getActivePath).mockResolvedValue([
        {
            id: 'message-1',
            message: {
                role: 'assistant',
                content: [{ type: 'tool_use', id: toolCallId, name: 'delegate', input: {} }],
            },
        },
    ] as never)
}

describe('POST /api/chat/[chatId]/approve for a sub-agent', () => {
    afterEach(() => {
        vi.clearAllMocks()
    })

    it('accepts an approval whose delegate call is on the active branch', async () => {
        vi.mocked(chatRepository.get).mockResolvedValue({ userId: 'user-1' } as never)
        vi.mocked(toolApprovalRepository.getWithContext).mockResolvedValue(approval({}) as never)
        vi.mocked(toolApprovalRepository.resolveMany).mockResolvedValue([approval({})] as never)
        onActivePath(DELEGATE_ID)

        const response = await POST(makeEvent('approved'))

        expect(response.status).toBe(200)
        expect(await response.json()).toMatchObject({ status: 'approved', resume: true })
    })

    it('denies without writing a result into the chat, and resumes it', async () => {
        vi.mocked(chatRepository.get).mockResolvedValue({ userId: 'user-1' } as never)
        vi.mocked(toolApprovalRepository.getWithContext).mockResolvedValue(approval({}) as never)
        vi.mocked(toolApprovalRepository.resolveMany).mockResolvedValue([approval({})] as never)
        onActivePath(DELEGATE_ID)

        const response = await POST(makeEvent('denied'))

        expect(response.status).toBe(200)
        expect(await response.json()).toMatchObject({ denialMessageId: null, resume: true })
        expect(chatMessageRepository.create).not.toHaveBeenCalled()
    })

    it('rejects an approval whose delegate call is not on the active branch', async () => {
        vi.mocked(chatRepository.get).mockResolvedValue({ userId: 'user-1' } as never)
        vi.mocked(toolApprovalRepository.getWithContext).mockResolvedValue(approval({}) as never)
        onActivePath('toolu_other')

        const response = await POST(makeEvent('approved'))

        expect(response.status).toBe(409)
        expect(toolApprovalRepository.resolveMany).not.toHaveBeenCalled()
    })
})
