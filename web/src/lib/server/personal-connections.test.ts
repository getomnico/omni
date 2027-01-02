import { beforeEach, expect, it, vi } from 'vitest'
import type { Source } from '$lib/server/db/schema'
import type { Logger } from '$lib/server/logger'

const mocks = vi.hoisted(() => ({
    catalog: vi.fn(),
    orgSources: vi.fn(),
    loginSettings: vi.fn(),
}))
vi.mock('$lib/server/user-logins', () => ({ getUserLoginSettings: mocks.loginSettings }))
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
const load = (userSources: Source[] = []) =>
    loadPersonalConnectorOffers({
        email: 'mia@example.test',
        userSources,
        logger: { warn: vi.fn() } as unknown as Logger,
    })

beforeEach(() => {
    mocks.loginSettings.mockResolvedValue(new Map())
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

const nextcloud = {
    id: 'nextcloud',
    name: 'Nextcloud',
    description: 'Files',
    running: true,
    oauthProvider: null,
    individual: { available: false },
    sourceTypes: ['nextcloud'],
    personalSourceTypes: [],
    userLogin: { fields: [], docs_url: null, replaced_by_org_source: false },
}
const nextcloudSource = (scope: string) =>
    ({
        id: scope,
        sourceType: 'nextcloud',
        integrationType: 'connector',
        scope,
        config: scope === 'user' ? { user_login: true } : {},
        isActive: true,
        isDeleted: false,
        userFilterMode: 'all',
    }) as Source

it("offers a connector with the app's own login only when an admin allows it", async () => {
    mocks.catalog.mockResolvedValue({ connectors: [nextcloud], configuredProviders: new Set() })
    expect((await load()).availableToConnect).toEqual([])

    const servers = ['https://cloud.example.com']
    mocks.loginSettings.mockResolvedValue(new Map([['nextcloud', { enabled: true, servers }]]))
    const offers = await load()
    expect(offers.missingOAuthApps).toEqual([])
    expect(offers.availableToConnect).toMatchObject([{ id: 'nextcloud', userLogin: { servers } }])
    expect((await load([nextcloudSource('user')])).availableToConnect).toEqual([])
})

it.each([
    [false, 1, 0],
    [true, 0, 1],
])(
    'follows whether an org source replaces the own login: %s',
    async (replaced, offered, doubled) => {
        const userLogin = { ...nextcloud.userLogin, replaced_by_org_source: replaced }
        mocks.catalog.mockResolvedValue({
            connectors: [{ ...nextcloud, userLogin }],
            configuredProviders: new Set(),
        })
        mocks.loginSettings.mockResolvedValue(
            new Map([['nextcloud', { enabled: true, servers: ['https://cloud.example.com'] }]]),
        )
        mocks.orgSources.mockResolvedValue([nextcloudSource('org')])
        expect((await load()).availableToConnect).toHaveLength(offered)
        expect((await load([nextcloudSource('user')])).duplicateSourceIds).toHaveLength(doubled)
    },
)
