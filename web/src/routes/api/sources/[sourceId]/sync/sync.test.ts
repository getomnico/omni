import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/repositories/sources', () => ({
    sourcesRepository: { getById: vi.fn() },
}))
vi.mock('$lib/server/config', () => ({
    getConfig: () => ({ services: { connectorManagerUrl: 'http://connector.test' } }),
}))
vi.mock('$lib/server/logger', () => {
    const logger = { error: vi.fn() }
    return { logger, createLogger: () => logger }
})
vi.mock('$lib/server/db/connectors', () => ({ getSourceTypeOwner: vi.fn() }))

const { POST } = await import('./+server')
const { sourcesRepository } = await import('$lib/server/repositories/sources')
const { getSourceTypeOwner } = await import('$lib/server/db/connectors')

const fetchMock = vi.fn()

function makeEvent(user: { id: string; role: 'admin' | 'member' } | null) {
    return {
        params: { sourceId: 'source-1' },
        request: new Request('http://localhost/api/sources/source-1/sync', {
            method: 'POST',
            body: '{invalid',
        }),
        locals: { user },
    } as unknown as Parameters<typeof POST>[0]
}

async function statusOf(call: Promise<unknown>): Promise<number | undefined> {
    try {
        const result = await call
        return (result as Response).status
    } catch (err) {
        return (err as { status?: number }).status
    }
}

describe('POST /api/sources/[sourceId]/sync', () => {
    beforeEach(() => {
        vi.stubGlobal('fetch', fetchMock)
    })
    afterEach(() => {
        vi.clearAllMocks()
        vi.unstubAllGlobals()
    })

    it('rejects anonymous requests before body parsing or downstream work', async () => {
        const ctx = makeEvent(null)
        const bodySpy = vi.spyOn(ctx.request, 'json')

        expect(await statusOf(POST(ctx))).toBe(401)
        expect(bodySpy).not.toHaveBeenCalled()
        expect(sourcesRepository.getById).not.toHaveBeenCalled()
        expect(fetchMock).not.toHaveBeenCalled()
    })

    it('rejects non-owner members from triggering source sync', async () => {
        vi.mocked(sourcesRepository.getById).mockResolvedValue({
            id: 'source-1',
            isDeleted: false,
            createdBy: 'owner-1',
            scope: 'user',
            integrationType: 'google_drive',
            config: {},
        } as never)
        const ctx = makeEvent({ id: 'other-user', role: 'member' })

        expect(await statusOf(POST(ctx))).toBe(403)
        expect(fetchMock).not.toHaveBeenCalled()
    })

    it('refuses to sync a push source without calling the connector manager', async () => {
        vi.mocked(sourcesRepository.getById).mockResolvedValue({
            id: 'source-1',
            isDeleted: false,
            createdBy: 'admin-1',
            scope: 'org',
            sourceType: 'scim',
            integrationType: 'connector',
            config: {},
        } as never)
        vi.mocked(getSourceTypeOwner).mockResolvedValue({
            slug: 'scim',
            connectorId: 'scim',
            deliveryMode: 'push',
            defaultSyncIntervalSeconds: null,
        })
        const ctx = makeEvent({ id: 'admin-1', role: 'admin' })

        expect(await statusOf(POST(ctx))).toBe(400)
        expect(fetchMock).not.toHaveBeenCalled()
    })
})
