import { describe, expect, it, vi } from 'vitest'
import { load } from './+page.server'

const chat = { id: 'chat-1', userId: 'user-1', agentId: null, modelId: null, projectId: null }
const messages = [
    { id: 'm1', message: { role: 'user', content: 'hi' } },
    { id: 'm2', message: { role: 'assistant', content: 'hello' } },
]

vi.mock('$lib/server/db/chats.js', () => ({
    chatRepository: { get: vi.fn(async () => chat) },
    chatMessageRepository: {
        getByChatId: vi.fn(async () => messages),
        getActivePath: vi.fn(async () => messages),
    },
}))
vi.mock('$lib/server/chat-events.js', () => ({ getUnreadAfter: vi.fn(async () => null) }))
vi.mock('$lib/server/db/model-providers.js', () => ({ getModel: vi.fn() }))
vi.mock('$lib/server/db/agents.js', () => ({ getAgent: vi.fn() }))
vi.mock('$lib/server/db/tool-approvals.js', () => ({
    toolApprovalRepository: {
        getPendingForChatAll: vi.fn(async () => []),
        getForChatAll: vi.fn(async () => []),
        getAutomaticForChat: vi.fn(async () => []),
    },
}))
vi.mock('$lib/server/db/configuration.js', () => ({
    skipApprovalsEnabled: vi.fn(async () => true),
}))
vi.mock('$lib/server/db/projects.js', () => ({
    ProjectRepository: class {
        async getByUserId() {
            return []
        }
    },
}))
vi.mock('$lib/server/repositories/sources.js', () => ({
    SourcesRepository: class {
        async getVisibleActiveForUser() {
            return []
        }
    },
}))
vi.mock('$lib/server/extensions/registry.js', () => ({
    serverExtensions: [
        {
            id: 'broken',
            chatPageLoad: async () => {
                throw new Error('extension failed')
            },
        },
        {
            id: 'working',
            chatPageLoad: async ({ messageIds }: { messageIds: string[] }) => ({ messageIds }),
        },
    ],
}))

describe('chat page load', () => {
    it('returns the page data when an extension chatPageLoad fails', async () => {
        const warn = vi.fn()
        const result = (await load({
            params: { chatId: 'chat-1' },
            locals: { user: { id: 'user-1', role: 'user' }, logger: { warn } },
            fetch: vi.fn(),
            depends: vi.fn(),
        } as never)) as Exclude<Awaited<ReturnType<typeof load>>, void>

        expect(result.chat).toMatchObject(chat)
        expect(result.messages).toBe(messages)
        expect(result.extensions).toEqual({
            broken: undefined,
            working: { messageIds: ['m1', 'm2'] },
        })
        expect(warn).toHaveBeenCalledWith(
            'Extension chatPageLoad failed',
            expect.objectContaining({ extensionId: 'broken', chatId: 'chat-1' }),
        )
    })
})
