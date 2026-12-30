import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/db/chats.js', () => ({
    chatRepository: { get: vi.fn() },
    chatMessageRepository: { getActivePath: vi.fn(), create: vi.fn() },
}))
vi.mock('$lib/server/db/tool-approvals.js', () => ({
    toolApprovalRepository: { getWithContext: vi.fn(), resolveMany: vi.fn() },
}))
vi.mock('$lib/server/db/configuration', () => ({ skipApprovalsEnabled: vi.fn(async () => true) }))
vi.mock('$lib/server/db/always-allowed-actions', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/db/always-allowed-actions')>()),
    addAlwaysAllowedActions: vi.fn(),
}))

const { POST } = await import('./+server')
const { chatRepository, chatMessageRepository } = await import('$lib/server/db/chats.js')
const { toolApprovalRepository } = await import('$lib/server/db/tool-approvals.js')

const { skipApprovalsEnabled } = await import('$lib/server/db/configuration')
const { addAlwaysAllowedActions } = await import('$lib/server/db/always-allowed-actions')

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

function makeEvent(decision: 'approved' | 'denied', alwaysAllow?: boolean) {
    const logger = { info: vi.fn(), error: vi.fn() }
    return {
        params: { chatId: 'chat-1' },
        request: new Request('http://localhost/api/chat/chat-1/approve', {
            method: 'POST',
            body: JSON.stringify({ approvalIds: ['approval-1'], decision, alwaysAllow }),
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
        expect(await response.json()).toMatchObject({ status: 'approved' })
    })

    it('denies without writing a result into the chat', async () => {
        vi.mocked(chatRepository.get).mockResolvedValue({ userId: 'user-1' } as never)
        vi.mocked(toolApprovalRepository.getWithContext).mockResolvedValue(approval({}) as never)
        vi.mocked(toolApprovalRepository.resolveMany).mockResolvedValue([approval({})] as never)
        onActivePath(DELEGATE_ID)

        const response = await POST(makeEvent('denied'))

        expect(response.status).toBe(200)
        expect(await response.json()).toMatchObject({ denialMessageId: null })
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

describe('POST /api/chat/[chatId]/approve with alwaysAllow', () => {
    const allowable = {
        sourceId: 'source-1',
        sourceType: 'gmail',
        actionName: 'send_email',
        toolInput: { to: 'a@example.test', body: 'x'.repeat(5000) },
    }

    function pending(overrides: Record<string, unknown>) {
        vi.mocked(chatRepository.get).mockResolvedValue({ userId: 'user-1' } as never)
        vi.mocked(toolApprovalRepository.getWithContext).mockResolvedValue(
            approval(overrides) as never,
        )
        vi.mocked(toolApprovalRepository.resolveMany).mockResolvedValue([
            approval(overrides),
        ] as never)
        onActivePath(DELEGATE_ID)
    }

    afterEach(() => {
        vi.clearAllMocks()
    })

    it('saves the stored call as the example, with long text cut', async () => {
        pending(allowable)

        expect((await POST(makeEvent('approved', true))).status).toBe(200)

        const [userId, actions] = vi.mocked(addAlwaysAllowedActions).mock.lastCall!
        expect(userId).toBe('user-1')
        expect(actions).toEqual([
            {
                id: expect.any(String),
                source_id: 'source-1',
                source_type: 'gmail',
                action_name: 'send_email',
                example: { to: 'a@example.test', body: `${'x'.repeat(200)}…` },
            },
        ])
    })

    it('saves nothing for an ordinary approval', async () => {
        pending(allowable)
        expect((await POST(makeEvent('approved'))).status).toBe(200)
        expect(addAlwaysAllowedActions).not.toHaveBeenCalled()
    })

    it('refuses an action that only a person may approve', async () => {
        pending({ ...allowable, actionName: null })
        expect((await POST(makeEvent('approved', true))).status).toBe(400)
        expect(toolApprovalRepository.resolveMany).not.toHaveBeenCalled()
    })

    it('refuses when the admin turned it off', async () => {
        pending(allowable)
        vi.mocked(skipApprovalsEnabled).mockResolvedValueOnce(false)
        expect((await POST(makeEvent('approved', true))).status).toBe(403)
        expect(toolApprovalRepository.resolveMany).not.toHaveBeenCalled()
        expect(addAlwaysAllowedActions).not.toHaveBeenCalled()
    })
})
