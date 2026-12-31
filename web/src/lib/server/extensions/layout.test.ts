import { describe, expect, it, vi } from 'vitest'
import type { Logger } from '$lib/server/logger'
import { loadLayoutExtensionData, loadSignInProviderLocks } from './layout'

const ctx = { userId: 'user-1', role: 'admin' }
const lock = (reason: string) => ({ reason, action: { label: 'Upgrade', href: '/up' } })

function fakeLogger() {
    return { warn: vi.fn() } as unknown as Logger & { warn: ReturnType<typeof vi.fn> }
}

describe('loadLayoutExtensionData', () => {
    it('keys results by extension id and skips extensions without layoutLoad', async () => {
        const layoutLoad = vi.fn(async () => ({ upgrade: true }))
        const result = await loadLayoutExtensionData(
            [{ id: 'plain' }, { id: 'a', layoutLoad }],
            ctx,
            fakeLogger(),
        )
        expect(layoutLoad).toHaveBeenCalledWith(ctx)
        expect(result).toEqual({ a: { upgrade: true } })
    })

    it('gives a failing or slow extension undefined and logs it', async () => {
        const logger = fakeLogger()
        const result = await loadLayoutExtensionData(
            [
                { id: 'bad', layoutLoad: async () => Promise.reject(new Error('boom')) },
                { id: 'slow', layoutLoad: () => new Promise(() => {}) },
                { id: 'ok', layoutLoad: async () => 1 },
            ],
            ctx,
            logger,
            20,
        )
        expect(result).toEqual({ bad: undefined, slow: undefined, ok: 1 })
        expect(logger.warn).toHaveBeenCalledTimes(2)
    })
})

describe('loadSignInProviderLocks', () => {
    it('merges locks, first extension wins, and a failing one locks nothing', async () => {
        const logger = fakeLogger()
        const locks = await loadSignInProviderLocks(
            [
                { id: 'a', lockedSignInProviders: async () => ({ okta: lock('a') }) },
                { id: 'bad', lockedSignInProviders: async () => Promise.reject(new Error('x')) },
                {
                    id: 'b',
                    lockedSignInProviders: async () => ({ okta: lock('b'), entra: lock('b') }),
                },
            ],
            logger,
        )
        expect(locks).toEqual({ okta: lock('a'), entra: lock('b') })
        expect(logger.warn).toHaveBeenCalledTimes(1)
    })

    it('locks every provider when an extension fails and failClosed is set', async () => {
        const locks = await loadSignInProviderLocks(
            [{ id: 'bad', lockedSignInProviders: async () => Promise.reject(new Error('x')) }],
            fakeLogger(),
            { failClosed: true },
        )
        expect(Object.keys(locks).sort()).toEqual(['entra', 'okta'])
    })
})
