import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { IntegrationType } from '$lib/types'
import type * as ConnectorOAuth from './connectorOAuth'
import { getOAuthApp, type OAuthAppSource } from './appStatus'

const mocks = vi.hoisted(() => ({ catalog: vi.fn(), stored: vi.fn(), remote: vi.fn() }))

vi.mock('../connector-catalog', () => ({ fetchConnectorCatalog: mocks.catalog }))
vi.mock('./connectorOAuth', async (importOriginal) => {
    const actual = await importOriginal<typeof ConnectorOAuth>()
    return {
        ...actual,
        getOAuthConfigForSource: mocks.remote,
        loadStoredClientConfig: mocks.stored,
    }
})

const source = (sourceType: string, config: Record<string, unknown> = {}): OAuthAppSource => ({
    id: 'source-1',
    name: 'Our source',
    sourceType,
    integrationType: IntegrationType.CONNECTOR,
    config,
})

const entry = (oauth: Record<string, unknown> | null) => ({
    source_type: 'acme',
    manifest: { display_name: 'Acme', oauth },
})
const plain = { provider: 'acme', scopes: {}, token_endpoint_auth_method: 'client_secret_post' }
const registersItself = {
    ...plain,
    registration_endpoint: 'https://acme.test/register',
    token_endpoint_auth_method: 'none',
}
const needsToken = { ...registersItself, registration_requires_initial_access_token: true }
const settingsHref = '/admin/settings/integrations?tab=oauth&provider=acme'
const missing = { state: 'missing', displayName: 'Acme', settingsHref }

describe('getOAuthApp', () => {
    beforeEach(() => {
        mocks.catalog.mockResolvedValue([entry(plain)])
        mocks.stored.mockReset().mockResolvedValue({})
    })

    it('is missing until the app has its credentials', async () => {
        expect(await getOAuthApp(source('acme'))).toEqual(missing)
        mocks.stored.mockResolvedValue({ oauth_client_id: 'id' })
        expect(await getOAuthApp(source('acme'))).toEqual(missing)
        mocks.stored.mockResolvedValue({ oauth_client_id: 'id', oauth_client_secret: 's' })
        expect(await getOAuthApp(source('acme'))).toEqual({ state: 'ready', settingsHref })
    })

    it('needs no admin when Omni registers the app itself', async () => {
        mocks.catalog.mockResolvedValue([entry(registersItself)])
        expect(await getOAuthApp(source('acme'))).toBeNull()
    })

    it('is missing while registration waits for a token', async () => {
        mocks.catalog.mockResolvedValue([entry(needsToken)])
        expect(await getOAuthApp(source('acme'))).toEqual(missing)
        mocks.stored.mockResolvedValue({ oauth_registration_initial_access_token: 'token' })
        expect(await getOAuthApp(source('acme'))).toEqual({ state: 'ready', settingsHref })
    })

    it('is missing again after the registration token was refused', async () => {
        mocks.catalog.mockResolvedValue([entry(needsToken)])
        mocks.stored.mockResolvedValue({
            oauth_registration_initial_access_token: 'token',
            oauth_registration_attempted_at: '1',
        })
        expect(await getOAuthApp(source('acme'))).toEqual(missing)
    })

    it('is missing when the stored client no longer works', async () => {
        const client = { oauth_client_id: 'id', oauth_client_secret: 's' }
        mocks.stored.mockResolvedValue({ ...client, oauth_client_secret_expires_at: '1' })
        expect(await getOAuthApp(source('acme'))).toEqual(missing)

        mocks.catalog.mockResolvedValue([entry(needsToken)])
        mocks.stored.mockResolvedValue({
            ...client,
            oauth_dynamic_client_registration: 'true',
            oauth_registration_endpoint: needsToken.registration_endpoint,
            oauth_redirect_uri: 'https://old-address.test/api/oauth/callback',
        })
        expect(await getOAuthApp(source('acme'))).toEqual(missing)
    })

    it('needs no app without sign-in', async () => {
        mocks.catalog.mockResolvedValue([entry(null)])
        expect(await getOAuthApp(source('acme'))).toBeNull()
    })

    it("checks and opens the source's own app", async () => {
        mocks.catalog.mockResolvedValue([
            entry({ ...plain, client_config_provider_template: 'acme:{source_id}' }),
        ])
        expect(await getOAuthApp(source('acme'))).toEqual({
            ...missing,
            settingsHref: '/admin/settings/integrations?tab=oauth&provider=acme%3Asource-1',
        })
        expect(mocks.stored).toHaveBeenCalledWith(
            'acme',
            expect.objectContaining({ client_config_provider: 'acme:source-1' }),
        )
    })

    it('sends an admin to the MCP server page for an MCP server', async () => {
        mocks.remote.mockResolvedValue({ ...plain, provider: 'remote_mcp:acme' })
        const server = { ...source('acme'), integrationType: IntegrationType.REMOTE_MCP }
        expect(await getOAuthApp(server)).toEqual({
            state: 'missing',
            displayName: 'Our source',
            settingsHref: '/admin/settings/mcp/source-1',
        })
    })

    it('reports a failed check, not a missing app', async () => {
        mocks.catalog.mockRejectedValue(new Error('connector manager down'))
        expect(await getOAuthApp(source('acme'))).toEqual({ state: 'check_failed' })
        mocks.catalog.mockResolvedValue([entry(plain)])
        mocks.stored.mockRejectedValue(new Error('database down'))
        expect(await getOAuthApp(source('acme'))).toEqual({ state: 'check_failed' })
    })
})

interface CatalogConnector {
    display_name: string
    source_types: { slug: string }[]
    oauth: Record<string, unknown> | null
}

const catalog = JSON.parse(
    readFileSync('../services/connector-manager/catalog.json', 'utf8'),
) as CatalogConnector[]

/** The app that each source type asks for, for every connector in the repo. */
const PROMPTS: Record<string, string | null> = {
    clickup: null,
    confluence: null,
    darwinbox: null,
    file_system: null,
    fireflies: null,
    github: 'GitHub',
    gmail: 'Google Workspace',
    google_ads: 'Google Ads',
    google_chat: null,
    google_drive: 'Google Workspace',
    hubspot: 'HubSpot',
    imap: null,
    jira: null,
    linear: null,
    local_files: null,
    ms_teams: 'Microsoft',
    nextcloud: null,
    notion: null,
    one_drive: 'Microsoft',
    outlook: 'Microsoft',
    outlook_calendar: 'Microsoft',
    paperless_ngx: null,
    salesforce: 'Salesforce',
    share_point: 'Microsoft',
    slack: null,
    snowflake: 'Snowflake',
    web: null,
    windshift: null,
    zendesk: null,
}

describe('connectors in the repo', () => {
    beforeEach(() => {
        mocks.stored.mockReset().mockResolvedValue({})
        mocks.catalog.mockResolvedValue(
            catalog.flatMap((connector) =>
                connector.source_types.map(({ slug }) => ({
                    source_type: slug,
                    manifest: { display_name: connector.display_name, oauth: connector.oauth },
                })),
            ),
        )
    })

    it('ask for an app only where an admin must add one', async () => {
        const slugs = catalog.flatMap((connector) => connector.source_types.map((t) => t.slug))
        const actual = Object.fromEntries(
            await Promise.all(
                slugs.map(async (slug) => {
                    const app = await getOAuthApp(source(slug, { mcp_enabled: true }))
                    return [slug, app?.state === 'missing' ? app.displayName : app] as const
                }),
            ),
        )
        expect(actual).toEqual(PROMPTS)
    })

    it('do not ask for the Snowflake app while its MCP tools are off', async () => {
        expect(await getOAuthApp(source('snowflake'))).toBeNull()
    })
})
