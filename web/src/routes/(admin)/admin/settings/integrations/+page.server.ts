import { requireAdmin } from '$lib/server/authHelpers'
import { getConfig } from '$lib/server/config'
import { isGoogleDwdEnabled } from '$lib/server/google-dwd'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { getAllConnectorConfigsPublic } from '$lib/server/db/connector-configs'
import { listDeliveryModes } from '$lib/server/db/connectors'
import {
    callbackUrl,
    clientConfigProviderForSource,
    isAutoManagedOAuthProvider,
    isClientConfigComplete,
    oauthServiceBaseUrl,
    tokenEndpointAuthMethodForConfig,
    type OAuthManifestConfig,
} from '$lib/server/oauth/connectorOAuth'
import type { Source, SyncRun } from '$lib/server/db/schema'
import { IntegrationType, supportsDataSync, type AccessMode } from '$lib/types'
import { coveredSourceTypes, type ConnectorCard } from '$lib/connector-setup'
import { countIndividualConnections, loadConnectorCatalog } from '$lib/server/connector-setup'
import { isSyncDisabledSource } from '$lib/utils/sources'
import type { PageServerLoad } from './$types'

const CONNECTOR_DISPLAY_ORDER: string[] = [
    // Productivity suites
    'google',
    'google_ads',
    'microsoft',
    'atlassian',
    // Communication
    'slack',
    'gmail',
    'imap',
    // Knowledge & docs
    'notion',
    'confluence',
    // Project management
    'linear',
    'jira',
    'clickup',
    // Dev tools
    'github',
    // CRM & sales
    'hubspot',
    'salesforce',
    'snowflake',
    // Customer support
    'zendesk',
    // Meetings
    'fireflies',
    // HRIS
    'darwinbox',
    // Other
    'nextcloud',
    'web',
    'filesystem',
    'paperless_ngx',
]

interface ConnectorInfo {
    source_type: string
    url: string
    healthy?: boolean
    manifest?: {
        connector_id?: string
        display_name?: string
        description?: string
        integration_type?: string
        source_types?: string[]
        actions?: unknown[]
        resources?: unknown[]
        oauth?: OAuthManifestConfig | null
        extra_schema?: unknown
        access_modes?: AccessMode[]
    }
}

export interface OAuthIntegrationProvider {
    provider: string
    displayName: string
    configured: boolean
    updatedAt: Date | null
    config: Record<string, unknown>
    registrationRequiresInitialAccessToken: boolean
}

function providerDisplayName(provider: string, connectors: ConnectorInfo[]): string {
    const connector = connectors.find((c) => c.manifest?.oauth?.provider === provider)
    if (connector?.manifest?.display_name) return connector.manifest.display_name
    return provider
        .split(/[_-]/)
        .map((part) => (part ? `${part[0].toUpperCase()}${part.slice(1)}` : part))
        .join(' ')
}

interface ConnectorManagerSourceOverview {
    source: {
        id: string
    }
    health: 'healthy' | 'unhealthy'
    sync_runs: Record<string, string | number | null>[]
}

function mapSyncRun(run: Record<string, string | number | null>): SyncRun {
    return {
        id: run.id as string,
        sourceId: run.source_id as string,
        syncType: run.sync_type as string,
        startedAt: new Date(run.started_at as string),
        completedAt: run.completed_at ? new Date(run.completed_at as string) : null,
        status: run.status as string,
        documentsScanned: run.documents_scanned as number | null,
        documentsProcessed: run.documents_processed as number | null,
        documentsUpdated: run.documents_updated as number | null,
        errorMessage: run.error_message as string | null,
        createdAt: new Date(run.created_at as string),
        updatedAt: new Date(run.updated_at as string),
    }
}

function describeFilter(source: Source): string {
    const count = (value: unknown): number => (Array.isArray(value) ? value.length : 0)
    if (source.userFilterMode === 'whitelist') {
        const n = count(source.userWhitelist)
        return `${n} ${n === 1 ? 'person' : 'people'}`
    }
    if (source.userFilterMode === 'blacklist') {
        const n = count(source.userBlacklist)
        return `everyone except ${n} ${n === 1 ? 'person' : 'people'}`
    }
    return 'everyone'
}

async function buildConnectorCards(
    connectorIds: string[],
    orgSources: Source[],
    adminEmail: string,
): Promise<ConnectorCard[]> {
    const catalog = await loadConnectorCatalog()
    const cards: ConnectorCard[] = []
    for (const id of connectorIds) {
        const info = catalog.connectors.find((connector) => connector.id === id)
        if (!info) continue
        const sources = orgSources.filter((source) => info.sourceTypes.includes(source.sourceType))
        cards.push({
            ...info,
            oauthConfigured: info.oauthProvider
                ? catalog.configuredProviders.has(info.oauthProvider)
                : false,
            orgSources: sources.map((source) => ({
                id: source.id,
                name: source.name,
                sourceType: source.sourceType,
                isActive: source.isActive,
                filter: describeFilter(source),
            })),
            individualConnections: await countIndividualConnections(info.personalSourceTypes),
            youAreCovered:
                coveredSourceTypes(info.personalSourceTypes, orgSources, adminEmail).length > 0,
        })
    }
    return cards
}

export const load: PageServerLoad = async ({ locals, fetch }) => {
    const { user } = requireAdmin(locals)

    const orgSources = await sourcesRepository.getOrgWide()
    const connectedSources = orgSources.filter((source) => supportsDataSync(source.integrationType))
    const syncSourceIds = connectedSources
        .filter((source) => !isSyncDisabledSource(source))
        .map((source) => source.id)
    const connectedSourceIdSet = new Set(syncSourceIds)
    const latestSyncRuns = await sourcesRepository.getLatestSyncRunsForSourceIds(syncSourceIds)
    const savedOAuthConfigs = await getAllConnectorConfigsPublic()
    const savedOAuthConfigByProvider = new Map(savedOAuthConfigs.map((row) => [row.provider, row]))

    // Fetch registered connectors from connector manager
    const config = getConfig()
    let availableIntegrations: {
        id: string
        name: string
        description: string
        connected: boolean
    }[] = []
    let oauthProviders: OAuthIntegrationProvider[] = []
    const sourceHealth = new Map<string, 'healthy' | 'unhealthy'>()

    // Windshift is a personal OAuth source configured at the server level.
    // The admin sets the base URLs here; the connector picks them up from
    // connector_configs via connector-manager.
    const savedWindshiftConfig = savedOAuthConfigByProvider.get('windshift')
    const windshiftConfig = (savedWindshiftConfig?.config ?? {}) as {
        base_url?: string
    }
    let windshiftRegistered = false
    let windshiftManifestBaseUrl: string | null = null

    let connectors: ConnectorInfo[] = []

    try {
        const [connectorsResponse, sourcesResponse] = await Promise.all([
            fetch(`${config.services.connectorManagerUrl}/connectors`),
            fetch(`${config.services.connectorManagerUrl}/sources`),
        ])

        if (sourcesResponse.ok) {
            const overviews = (await sourcesResponse.json()) as ConnectorManagerSourceOverview[]
            for (const overview of overviews) {
                if (!connectedSourceIdSet.has(overview.source.id)) continue
                sourceHealth.set(overview.source.id, overview.health)
                if (overview.sync_runs[0]) {
                    latestSyncRuns.set(overview.source.id, mapSyncRun(overview.sync_runs[0]))
                }
            }
        }

        if (connectorsResponse.ok) {
            connectors = await connectorsResponse.json()

            // Group by connector_id to build integration list
            const integrationMap = new Map<
                string,
                {
                    id: string
                    name: string
                    description: string
                    connected: boolean
                }
            >()
            const sourceTypesByOAuthProvider = new Map<string, Set<string>>()
            const oauthManifestByProvider = new Map<string, OAuthManifestConfig>()

            for (const connector of connectors) {
                if (connector.source_type === 'windshift') {
                    windshiftRegistered = true
                    const oauth = connector.manifest?.oauth
                    if (oauth?.auth_endpoint) {
                        windshiftManifestBaseUrl = oauthServiceBaseUrl(oauth.auth_endpoint)
                    }
                }
                if (connector.manifest?.integration_type === IntegrationType.REMOTE_MCP) continue
                const connectorId = connector.manifest?.connector_id ?? connector.source_type
                if (!integrationMap.has(connectorId)) {
                    integrationMap.set(connectorId, {
                        id: connectorId,
                        name: connector.manifest?.display_name ?? connectorId,
                        description: connector.manifest?.description ?? '',
                        connected: false,
                    })
                }
                const integration = integrationMap.get(connectorId)!
                if (connectedSources.some((s) => s.sourceType === connector.source_type)) {
                    integration.connected = true
                }

                const oauth = connector.manifest?.oauth
                if (oauth?.provider) {
                    oauthManifestByProvider.set(oauth.provider, oauth)
                    const sourceTypes = connector.manifest?.source_types?.length
                        ? connector.manifest.source_types
                        : [connector.source_type]

                    if (!sourceTypesByOAuthProvider.has(oauth.provider)) {
                        sourceTypesByOAuthProvider.set(oauth.provider, new Set())
                    }
                    const set = sourceTypesByOAuthProvider.get(oauth.provider)!
                    for (const sourceType of sourceTypes) {
                        if (oauth.scopes[sourceType]) set.add(sourceType)
                    }
                    if (set.size === 0) {
                        for (const sourceType of sourceTypes) set.add(sourceType)
                    }
                }
            }

            oauthProviders = Array.from(sourceTypesByOAuthProvider.keys())
                .filter((provider) => {
                    const manifest = oauthManifestByProvider.get(provider)
                    return (
                        !provider.startsWith('remote_mcp:') &&
                        !manifest?.client_config_provider_template &&
                        !isAutoManagedOAuthProvider(manifest)
                    )
                })
                .map((provider) => {
                    const saved = savedOAuthConfigByProvider.get(provider)
                    const manifest = oauthManifestByProvider.get(provider)
                    const tokenEndpointAuthMethod = tokenEndpointAuthMethodForConfig(
                        saved?.config,
                        manifest,
                    )
                    return {
                        provider,
                        displayName: providerDisplayName(provider, connectors),
                        configured: isClientConfigComplete(saved?.config, tokenEndpointAuthMethod),
                        updatedAt: saved?.updatedAt ?? null,
                        config: saved?.config ?? {},
                        registrationRequiresInitialAccessToken:
                            manifest?.registration_requires_initial_access_token === true,
                    }
                })

            for (const [manifestProvider, manifest] of oauthManifestByProvider) {
                const sourceTypes = sourceTypesByOAuthProvider.get(manifestProvider) ?? new Set()
                if (!manifest.client_config_provider_template) continue
                for (const source of connectedSources) {
                    if (!sourceTypes.has(source.sourceType)) continue
                    const provider = clientConfigProviderForSource(manifest, source.id)
                    const saved = savedOAuthConfigByProvider.get(provider)
                    const tokenEndpointAuthMethod = tokenEndpointAuthMethodForConfig(
                        saved?.config,
                        manifest,
                    )
                    // A source whose client is auto-registered via dynamic
                    // client registration needs no admin attention; hide the
                    // row unless an action is still pending (e.g. supplying
                    // the required registration token for a DCR provider).
                    const dcrManaged = saved?.config.oauth_dynamic_client_registration === 'true'
                    const registrationTokenPending =
                        manifest.registration_requires_initial_access_token === true &&
                        !saved?.config.oauth_registration_initial_access_token
                    if (dcrManaged && !registrationTokenPending) continue
                    oauthProviders.push({
                        provider,
                        displayName: `${providerDisplayName(manifestProvider, connectors)} — ${source.name}`,
                        configured:
                            dcrManaged ||
                            isClientConfigComplete(saved?.config, tokenEndpointAuthMethod),
                        updatedAt: saved?.updatedAt ?? null,
                        config: saved?.config ?? {},
                        registrationRequiresInitialAccessToken:
                            manifest.registration_requires_initial_access_token === true,
                    })
                }
            }

            oauthProviders.sort((a, b) => a.displayName.localeCompare(b.displayName))

            availableIntegrations = Array.from(integrationMap.values())
                // Windshift is a personal OAuth source. Users connect it on the personal Integrations page.
                .filter((integration) => integration.id !== 'windshift')
                .sort((a, b) => {
                    const idxA = CONNECTOR_DISPLAY_ORDER.indexOf(a.id)
                    const idxB = CONNECTOR_DISPLAY_ORDER.indexOf(b.id)
                    const orderA = idxA === -1 ? CONNECTOR_DISPLAY_ORDER.length : idxA
                    const orderB = idxB === -1 ? CONNECTOR_DISPLAY_ORDER.length : idxB
                    return orderA !== orderB ? orderA - orderB : a.id.localeCompare(b.id)
                })
        }
    } catch (error) {
        locals.logger.error('Failed to fetch connector manager data', error)
    }

    const connectorCards = await buildConnectorCards(
        availableIntegrations.map((integration) => integration.id),
        orgSources,
        user.email,
    ).catch((error) => {
        locals.logger.error('Failed to build connector cards', error)
        return []
    })

    // Load MCP tab data
    const mcpTab: {
        sources: {
            id: string
            name: string
            sourceType: string
            authType: string | null
            config: Record<string, unknown>
            isActive: boolean
        }[]
        manifestBySourceType: Record<string, { toolCount: number; resourceCount: number }>
    } = { sources: [], manifestBySourceType: {} }

    try {
        const sourceResponse = await fetch('/api/remote-mcp')
        if (sourceResponse.ok) {
            mcpTab.sources = await sourceResponse.json()
        }

        for (const c of connectors) {
            if (c.manifest?.integration_type === IntegrationType.REMOTE_MCP) {
                mcpTab.manifestBySourceType[c.source_type] = {
                    toolCount: c.manifest.actions?.length ?? 0,
                    resourceCount: c.manifest.resources?.length ?? 0,
                }
            }
        }
    } catch (error) {
        locals.logger.warn('Failed to fetch MCP tab data', error)
    }

    // An extension pushes data into a push source, so it has no sync or
    // settings here.
    const deliveryModes = await listDeliveryModes()
    const pushSourceIds = connectedSources
        .filter((source) => deliveryModes.get(source.sourceType) === 'push')
        .map((source) => source.id)

    return {
        connectedSources,
        pushSourceIds,
        latestSyncRuns,
        sourceHealth,
        availableIntegrations,
        connectorCards,
        oauthProviders,
        googleDwdEnabled: isGoogleDwdEnabled(connectors),
        oauthRedirectUri: callbackUrl(),
        mcpTab,
        windshiftConfig,
        windshiftRegistered,
        // Effective URL when the connector is serving via env-var fallback
        // (deployments that predate the UI setting).
        windshiftEffectiveBaseUrl: windshiftConfig.base_url ?? windshiftManifestBaseUrl,
    }
}
