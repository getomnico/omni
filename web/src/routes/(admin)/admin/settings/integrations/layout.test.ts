import { afterEach, expect, it, vi } from 'vitest'

vi.mock('$lib/server/config', () => ({
    getConfig: () => ({ services: { connectorManagerUrl: 'http://connector-manager.test' } }),
}))
vi.mock('$lib/server/connector-catalog', () => ({ fetchConnectorRunState: vi.fn() }))
vi.mock('$lib/server/connector-setup', () => ({ loadConnectorSetupForSourceType: vi.fn() }))
vi.mock('$lib/server/oauth/appStatus', () => ({ getOAuthApp: vi.fn() }))
vi.mock('$lib/server/oauth/connectorOAuth', () => ({
    getOAuthConfigForSource: vi.fn(),
}))
vi.mock('$lib/server/sources/tools', () => ({
    fetchToolConnectors: vi.fn(),
    getSourceTools: vi.fn(),
}))
vi.mock('$lib/server/repositories/sources', () => ({ sourcesRepository: {} }))

import { load } from './+layout.server.js'

afterEach(() => vi.unstubAllGlobals())

it('loads source details for admins only', async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 404 }))
    vi.stubGlobal('fetch', fetchMock)
    const loadAs = async (role: string) =>
        load({
            params: { sourceId: 'source-1' },
            locals: { user: { id: 'user-1', role }, session: {} },
        } as unknown as Parameters<typeof load>[0])

    await expect(loadAs('user')).rejects.toMatchObject({ status: 302, location: '/' })
    expect(fetchMock).not.toHaveBeenCalled()

    await loadAs('admin')
    expect(fetchMock).toHaveBeenCalledOnce()
})
