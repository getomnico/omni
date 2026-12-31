import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/db/chats', () => ({
    chatRepository: { get: vi.fn(), setApprovalMode: vi.fn() },
}))
vi.mock('$lib/server/db/configuration', () => ({ skipApprovalsEnabled: vi.fn(async () => true) }))
vi.mock('$lib/server/db/projects.js', () => ({ ProjectRepository: vi.fn() }))
vi.mock('$lib/server/extensions/events', () => ({ emitRequestEvent: vi.fn() }))

import { chatRepository } from '$lib/server/db/chats'
import { skipApprovalsEnabled } from '$lib/server/db/configuration'
import { GET, PATCH } from './+server.js'

const logger = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() }

function getChat(userId: string | null) {
    const event = {
        params: { chatId: 'chat-1' },
        locals: { user: userId ? { id: userId } : null, logger: { child: () => logger } },
    } as unknown as Parameters<typeof GET>[0]
    return GET(event)
}

describe('GET /api/chat/[chatId]', () => {
    beforeEach(() => {
        vi.mocked(chatRepository.get).mockResolvedValue({
            id: 'chat-1',
            userId: 'owner',
            title: 'Planning',
        } as never)
    })

    it('returns the chat to its owner', async () => {
        const response = await getChat('owner')

        expect(response.status).toBe(200)
        expect(await response.json()).toMatchObject({ id: 'chat-1', title: 'Planning' })
    })

    it('requires sign-in', async () => {
        expect((await getChat(null)).status).toBe(401)
    })

    it('is limited to the owner', async () => {
        const response = await getChat('someone-else')

        expect(response.status).toBe(403)
        expect(await response.json()).toEqual({ error: 'Forbidden' })
    })
})

describe('PATCH /api/chat/[chatId] approvalMode', () => {
    function setMode(userId: string, approvalMode: unknown) {
        const event = {
            params: { chatId: 'chat-1' },
            request: new Request('http://localhost/api/chat/chat-1', {
                method: 'PATCH',
                body: JSON.stringify({ approvalMode }),
            }),
            locals: { user: { id: userId }, logger: { child: () => logger } },
        } as unknown as Parameters<typeof PATCH>[0]
        return PATCH(event)
    }

    beforeEach(() => {
        vi.mocked(chatRepository.setApprovalMode).mockClear()
        vi.mocked(chatRepository.get).mockResolvedValue({ id: 'chat-1', userId: 'owner' } as never)
    })

    it("changes the owner's chat", async () => {
        expect((await setMode('owner', 'auto')).status).toBe(200)
        expect(chatRepository.setApprovalMode).toHaveBeenCalledWith('chat-1', 'auto')
    })

    it('refuses other people and unknown modes', async () => {
        expect((await setMode('someone-else', 'auto')).status).toBe(403)
        expect((await setMode('owner', 'everything')).status).toBe(400)
        expect(chatRepository.setApprovalMode).not.toHaveBeenCalled()
    })

    it('refuses auto, but not ask, when the admin turned it off', async () => {
        vi.mocked(skipApprovalsEnabled).mockResolvedValue(false)
        expect((await setMode('owner', 'auto')).status).toBe(403)
        expect((await setMode('owner', 'ask')).status).toBe(200)
        expect(chatRepository.setApprovalMode).toHaveBeenCalledExactlyOnceWith('chat-1', 'ask')
    })
})
