import { describe, expect, it, vi } from 'vitest'
import type { Logger } from '$lib/server/logger'
import { loadChatPageExtensionData } from './chat-page'
import type { OmniServerExtension } from './types'

const ctx = { chatId: 'chat-1', userId: 'user-1', messageIds: ['m1', 'm2'] }

function fakeLogger() {
    return { warn: vi.fn() } as unknown as Logger & { warn: ReturnType<typeof vi.fn> }
}

describe('loadChatPageExtensionData', () => {
    it('returns an empty object when no extension has chatPageLoad', async () => {
        const logger = fakeLogger()
        const result = await loadChatPageExtensionData([{ id: 'plain' }], ctx, logger)
        expect(result).toEqual({})
        expect(logger.warn).not.toHaveBeenCalled()
    })

    it('keys results by extension id and passes the context through', async () => {
        const chatPageLoad = vi.fn(async () => ({ votes: 3 }))
        const result = await loadChatPageExtensionData(
            [{ id: 'a', chatPageLoad }],
            ctx,
            fakeLogger(),
        )
        expect(chatPageLoad).toHaveBeenCalledWith(ctx)
        expect(result).toEqual({ a: { votes: 3 } })
    })

    it('gives a failing extension undefined, logs it, and keeps the others', async () => {
        const logger = fakeLogger()
        const extensions: OmniServerExtension[] = [
            {
                id: 'broken',
                chatPageLoad: async () => {
                    throw new Error('boom')
                },
            },
            { id: 'ok', chatPageLoad: async () => 'fine' },
        ]
        const result = await loadChatPageExtensionData(extensions, ctx, logger)
        expect(result).toEqual({ broken: undefined, ok: 'fine' })
        expect(logger.warn).toHaveBeenCalledTimes(1)
        expect(logger.warn.mock.calls[0][1]).toMatchObject({ extensionId: 'broken' })
    })

    it('gives a slow extension undefined after the timeout', async () => {
        const logger = fakeLogger()
        const extensions: OmniServerExtension[] = [
            { id: 'slow', chatPageLoad: () => new Promise(() => {}) },
            { id: 'ok', chatPageLoad: async () => 1 },
        ]
        const result = await loadChatPageExtensionData(extensions, ctx, logger, 20)
        expect(result).toEqual({ slow: undefined, ok: 1 })
        expect(logger.warn.mock.calls[0][1]).toMatchObject({ extensionId: 'slow' })
    })
})
