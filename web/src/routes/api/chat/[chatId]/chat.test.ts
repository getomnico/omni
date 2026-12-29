import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/db/chats', () => ({ chatRepository: { get: vi.fn() } }))
vi.mock('$lib/server/db/projects.js', () => ({ ProjectRepository: vi.fn() }))
vi.mock('$lib/server/extensions/events', () => ({ emitRequestEvent: vi.fn() }))

import { chatRepository } from '$lib/server/db/chats'
import { GET } from './+server.js'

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
