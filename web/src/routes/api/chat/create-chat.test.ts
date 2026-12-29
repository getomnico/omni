import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AIModel } from '$lib/server/ai-models'

const aiModels = new Map<string, AIModel>()

vi.mock('$lib/server/ai-models', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/ai-models')>()),
    fetchAIModels: vi.fn(async () => aiModels),
}))
vi.mock('$lib/server/db/chats', () => ({
    chatRepository: { create: vi.fn(async () => ({ id: 'chat-1' })) },
}))
vi.mock('$lib/server/db/configuration', () => ({ skipApprovalsEnabled: vi.fn(async () => true) }))
vi.mock('$lib/server/db/projects.js', () => ({ ProjectRepository: vi.fn() }))

const { POST } = await import('./+server')
const { chatRepository } = await import('$lib/server/db/chats')
const { skipApprovalsEnabled } = await import('$lib/server/db/configuration')

function model(id: string, routingTier: AIModel['routingTier']): AIModel {
    return { id, supportsVision: true, routingTier, tierListVersion: 1 }
}

async function createChat(body: unknown): Promise<Response> {
    const logger = {
        child: () => logger,
        warn: vi.fn(),
        debug: vi.fn(),
        info: vi.fn(),
        error: vi.fn(),
    }
    const event = {
        request: new Request('http://localhost/api/chat', {
            method: 'POST',
            body: JSON.stringify(body),
        }),
        locals: { user: { id: 'user-1' }, logger },
    } as unknown as Parameters<typeof POST>[0]
    return POST(event)
}

describe('POST /api/chat', () => {
    beforeEach(() => {
        aiModels.clear()
        vi.mocked(chatRepository.create).mockClear()
    })

    it('creates an Auto chat with no model when models are rated', async () => {
        aiModels.set('m1', model('m1', 'fast'))
        aiModels.set('m2', model('m2', 'frontier'))

        const response = await createChat({ modelSelection: 'auto' })

        expect(response.status).toBe(200)
        expect(chatRepository.create).toHaveBeenCalledWith(
            'user-1',
            undefined,
            undefined,
            undefined,
            undefined,
            'ask',
        )
    })

    it('creates an Auto chat when only one tier is rated', async () => {
        aiModels.set('m1', model('m1', 'balanced'))
        aiModels.set('m2', model('m2', null))

        const response = await createChat({ modelSelection: 'auto' })

        expect(response.status).toBe(200)
    })

    it('refuses Auto when no model is rated', async () => {
        aiModels.set('m1', model('m1', null))

        const response = await createChat({ modelSelection: 'auto' })

        expect(response.status).toBe(400)
        expect(chatRepository.create).not.toHaveBeenCalled()
    })

    it('refuses an Auto chat that names a model', async () => {
        aiModels.set('m1', model('m1', 'fast'))
        aiModels.set('m2', model('m2', 'frontier'))

        const response = await createChat({ modelSelection: 'auto', modelId: 'm1' })

        expect(response.status).toBe(400)
    })

    it('keeps manual chats as they were', async () => {
        const response = await createChat({ modelId: 'm1' })

        expect(response.status).toBe(200)
        expect(chatRepository.create).toHaveBeenCalledWith(
            'user-1',
            undefined,
            'm1',
            undefined,
            undefined,
            'ask',
        )
    })

    it('starts in auto-approve only where the workspace allows it', async () => {
        await createChat({ approvalMode: 'auto' })
        expect(vi.mocked(chatRepository.create).mock.lastCall?.[5]).toBe('auto')

        vi.mocked(skipApprovalsEnabled).mockResolvedValueOnce(false)
        await createChat({ approvalMode: 'auto' })
        expect(vi.mocked(chatRepository.create).mock.lastCall?.[5]).toBe('ask')

        expect((await createChat({ approvalMode: 'everything' })).status).toBe(400)
    })
})
