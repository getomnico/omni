import { beforeEach, expect, it, vi } from 'vitest'
import type { Source } from '$lib/server/db/schema'
import type { Logger } from '$lib/server/logger'

const mocks = vi.hoisted(() => ({ catalog: vi.fn(), orgSources: vi.fn() }))
vi.mock('$lib/server/connector-setup', () => ({ loadConnectorCatalog: mocks.catalog }))
vi.mock('$lib/server/repositories/sources', () => ({
    sourcesRepository: { getOrgWide: mocks.orgSources },
}))

import { loadPersonalConnectorOffers } from './personal-connections'

const github = {
    id: 'github',
    name: 'GitHub',
    description: 'Code',
    running: true,
    oauthProvider: 'github',
    individual: { available: true },
    sourceTypes: ['github'],
    personalSourceTypes: ['github'],
}
const missing = {
    state: 'missing',
    displayName: 'GitHub',
    settingsHref: '/admin/settings/integrations?tab=oauth&provider=github',
}
const load = () =>
    loadPersonalConnectorOffers({
        email: 'mia@example.test',
        userSources: [],
        logger: { warn: vi.fn() } as unknown as Logger,
    })

beforeEach(() => {
    mocks.orgSources.mockResolvedValue([])
    mocks.catalog.mockResolvedValue({ connectors: [github], configuredProviders: new Set() })
})

it('asks for a missing app instead of offering the connection', async () => {
    expect(await load()).toMatchObject({ availableToConnect: [], missingOAuthApps: [missing] })
})

it('offers the connection once the app exists', async () => {
    mocks.catalog.mockResolvedValue({
        connectors: [github],
        configuredProviders: new Set(['github']),
    })
    const offers = await load()
    expect(offers.missingOAuthApps).toEqual([])
    expect(offers.availableToConnect.map((offer) => offer.id)).toEqual(['github'])
})

it('asks for no app when the organization already connected it', async () => {
    mocks.orgSources.mockResolvedValue([
        {
            sourceType: 'github',
            integrationType: 'connector',
            scope: 'org',
            isActive: true,
            isDeleted: false,
            userFilterMode: 'all',
        } as Source,
    ])
    expect((await load()).missingOAuthApps).toEqual([])
})

it('reports a failed check when the connector list is not available', async () => {
    mocks.catalog.mockRejectedValue(new Error('connector manager down'))
    expect((await load()).missingOAuthApps).toEqual([{ state: 'check_failed' }])
})
