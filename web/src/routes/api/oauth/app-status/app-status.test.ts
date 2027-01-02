import { beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ source: vi.fn() }))
vi.mock('$lib/server/db/sources', () => ({ getSourceById: mocks.source }))
vi.mock('$lib/server/oauth/appStatus', () => ({
    getOAuthApp: async () => ({ state: 'check_failed' }),
}))

import { GET } from './+server'

const check = (query = '?source_id=source-1', user: { id: string } | null = { id: 'me' }) =>
    GET({
        url: new URL(`http://omni.test/api/oauth/app-status${query}`),
        locals: { user },
    } as unknown as Parameters<typeof GET>[0])

beforeEach(() => {
    mocks.source.mockResolvedValue({ isDeleted: false, scope: 'org', createdBy: 'admin' })
})

it('answers for organization sources and for your own', async () => {
    expect(await (await check()).json()).toEqual({ state: 'check_failed' })
    mocks.source.mockResolvedValue({ isDeleted: false, scope: 'user', createdBy: 'me' })
    expect((await check()).status).toBe(200)
})

it('finds no deleted source and no personal source of someone else', async () => {
    for (const source of [
        null,
        { isDeleted: true, scope: 'org', createdBy: 'admin' },
        { isDeleted: false, scope: 'user', createdBy: 'someone-else' },
    ]) {
        mocks.source.mockResolvedValue(source)
        await expect(check()).rejects.toMatchObject({ status: 404 })
    }
})

it('needs a signed-in person and a source', async () => {
    await expect(check('?source_id=source-1', null)).rejects.toMatchObject({ status: 401 })
    await expect(check('')).rejects.toMatchObject({ status: 400 })
})
