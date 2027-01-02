import { serviceFetch } from '$lib/server/service-secret'
import { requireAdmin } from '$lib/server/authHelpers'
import { getConfig } from '$lib/server/config'
import { isGoogleDwdEnabled } from '$lib/server/google-dwd'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { getAllConnectorConfigsPublic } from '$lib/server/db/connector-configs'
import { listDeliveryModes } from '$lib/server/db/connectors'
import {
    fetchConnectorDeployment,
    fetchConnectorRunState,
    fetchConnectorCatalog,
    isOfferedConnector,
    type ConnectorCatalogEntry,
    type ConnectorRunState,
} from '$lib/server/connector-catalog'
import {
    callbackUrl,
    clientConfigProviderForSource,
    isAutoManagedOAuthProvider,
    isClientConfigComplete,
    oauthServiceBaseUrl,
    tokenEndpointAuthMethodForConfig,
    type OAuthManifestConfig,
} from '$lib/server/oauth/connectorOAuth'
import type { ConnectorDeployment } from '$lib/connector-enablement'
import type { SyncRun } from '$lib/server/db/schema'
import { getOAuthAppForSourceType } from '$lib/server/oauth/appStatus'
import { fetchToolConnectors, getSourceTools } from '$lib/server/sources/tools'
import { usableToolCount } from '$lib/types/source-tools'
import { IntegrationType, SourceType, supportsDataSync, type AccessMode } from '$lib/types'
import { compareConnectorsForDisplay, type ConnectorSetupInfo } from '$lib/connector-setup'
import { getUserLoginSettings } from '$lib/server/user-logins'
import type { UserLoginSettingsRow } from '$lib/user-login'
import { loadConnectorCatalog } from '$lib/server/connector-setup'
import { isSyncDisabledSource } from '$lib/utils/sources'
import { fail } from '@sveltejs/kit'
import {
    GLOBAL_CONFIGURATION_KEYS,
    setTypedGlobal,
    skipApprovalsEnabled,
} from '$lib/server/db/configuration'
import { emitSettingsChanged } from '$lib/server/extensions/admin-events'
import type { Actions, PageServerLoad } from './$types'

interface LiveConnectorInfo {
    source_type: string
    manifest?: {
        integration_type?: string
        actions?: unknown[]
        resources?: unknown[]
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

function providerDisplayName(provider: string, connectors: ConnectorCatalogEntry[]): string {
    const connector = connectors.find((c) => c.manifest.oauth?.provider === provider)
    if (connector) return connector.manifest.display_name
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

async function buildConnectorCards(connectorIds: string[]): Promise<ConnectorSetupInfo[]> {
    const catalog = await loadConnectorCatalog()
    return connectorIds.flatMap((id) => catalog.connectors.filter((c) => c.id === id))
}

async function loadUserLoginRows(cards: ConnectorSetupInfo[]): Promise<UserLoginSettingsRow[]> {
    const saved = await getUserLoginSettings()
    return cards.flatMap(({ id, name, userLogin }) =>
        userLogin
            ? [
                  {
                      id,
                      name,
                      serverPlaceholder: userLogin.server.placeholder,
                      enabled: saved.get(id)?.enabled ?? false,
                      servers: saved.get(id)?.servers ?? [],
                  },
              ]
            : [],
    )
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
        description: string | null
        connected: boolean
        running: boolean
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
    let windshiftManifestBaseUrl: string | null = null

    let connectors: ConnectorCatalogEntry[] = []
    let liveConnectors: LiveConnectorInfo[] = []
    let connectorRunState: ConnectorRunState | null = null
    let connectorDeployment: ConnectorDeployment | null = null

    try {
        const [catalog, runState, deployment, liveConnectorsResponse, sourcesResponse] =
            await Promise.all([
                fetchConnectorCatalog(),
                fetchConnectorRunState(),
                fetchConnectorDeployment(),
                serviceFetch(`${config.services.connectorManagerUrl}/connectors`),
                serviceFetch(`${config.services.connectorManagerUrl}/sources`),
            ])
        // A hidden connector can't be added, but its sources still need their OAuth app.
        connectors = catalog.filter(
            (connector) =>
                isOfferedConnector(connector) ||
                connectedSources.some((source) => source.sourceType === connector.source_type),
        )
        connectorRunState = runState
        connectorDeployment = deployment
        if (liveConnectorsResponse.ok) {
            liveConnectors = await liveConnectorsResponse.json()
        }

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

        // Group by connector_id to build integration list
        const integrationMap = new Map<
            string,
            {
                id: string
                name: string
                description: string | null
                connected: boolean
                running: boolean
            }
        >()
        const sourceTypesByOAuthProvider = new Map<string, Set<string>>()
        const oauthManifestByProvider = new Map<string, OAuthManifestConfig>()

        for (const connector of connectors) {
            if (connector.source_type === 'windshift') {
                const oauth = connector.manifest.oauth
                if (oauth?.auth_endpoint) {
                    windshiftManifestBaseUrl = oauthServiceBaseUrl(oauth.auth_endpoint)
                }
            }
            if (connector.manifest.integration_type === IntegrationType.REMOTE_MCP) continue
            const connectorId = connector.manifest.connector_id
            if (isOfferedConnector(connector) && !integrationMap.has(connectorId)) {
                integrationMap.set(connectorId, {
                    id: connectorId,
                    name: connector.manifest.display_name,
                    description: connector.manifest.description,
                    connected: false,
                    running: connector.running,
                })
            }
            const integration = integrationMap.get(connectorId)
            if (
                integration &&
                connectedSources.some((s) => s.sourceType === connector.source_type)
            ) {
                integration.connected = true
            }

            const oauth = connector.manifest.oauth
            if (oauth?.provider) {
                oauthManifestByProvider.set(oauth.provider, oauth)
                const sourceTypes = connector.manifest.source_types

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

        availableIntegrations = Array.from(integrationMap.values()).sort(
            compareConnectorsForDisplay,
        )
    } catch (error) {
        locals.logger.error('Failed to fetch connector manager data', error)
    }

    const connectorCards = await buildConnectorCards(
        availableIntegrations.map((integration) => integration.id),
    ).catch((error) => {
        locals.logger.error('Failed to build connector cards', error)
        return []
    })

    const userLoginRows = await loadUserLoginRows(connectorCards).catch((error) => {
        locals.logger.error('Failed to load the settings of user connections', error)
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

        for (const c of liveConnectors) {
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

    const toolCounts: Record<string, number> = {}
    try {
        const toolConnectors = await fetchToolConnectors()
        for (const source of connectedSources) {
            const tools = await getSourceTools(toolConnectors, source, user.id)
            if (tools) toolCounts[source.id] = usableToolCount(tools)
        }
    } catch (error) {
        locals.logger.warn('Failed to count the tools of each source', error)
    }

    // An extension pushes data into a push source, so it has no sync or
    // settings here.
    const deliveryModes = await listDeliveryModes()
    const pushSourceIds = connectedSources
        .filter((source) => deliveryModes.get(source.sourceType) === 'push')
        .map((source) => source.id)

    return {
        connectedSources,
        toolCounts,
        pushSourceIds,
        latestSyncRuns,
        sourceHealth,
        connectorRunState,
        connectorDeployment,
        availableIntegrations,
        connectorCards,
        userLoginRows,
        oauthProviders,
        googleDwdEnabled: isGoogleDwdEnabled(connectors),
        oauthRedirectUri: callbackUrl(),
        googleAdsOAuthApp: await getOAuthAppForSourceType(SourceType.GOOGLE_ADS),
        mcpTab,
        skipApprovalsEnabled: await skipApprovalsEnabled(),
        windshiftConfig,
        // Effective URL when the connector is serving via env-var fallback
        // (deployments that predate the UI setting).
        windshiftEffectiveBaseUrl: windshiftConfig.base_url ?? windshiftManifestBaseUrl,
    }
}

export const actions: Actions = {
    setSkipApprovals: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const value = (await request.formData()).get('enabled')
        if (value !== 'true' && value !== 'false') {
            return fail(400, { error: 'Invalid setting' })
        }
        const enabled = value === 'true'

        try {
            const before = await skipApprovalsEnabled()
            await setTypedGlobal(GLOBAL_CONFIGURATION_KEYS.SKIP_APPROVALS_ENABLED, { enabled })
            await emitSettingsChanged(event, {
                area: 'workspace',
                setting: GLOBAL_CONFIGURATION_KEYS.SKIP_APPROVALS_ENABLED,
                before: { enabled: before },
                after: { enabled },
                safe: ['enabled'],
            })
            return { success: true }
        } catch (error) {
            locals.logger.error('Failed to save the skip approvals setting', error)
            return fail(500, { error: "Couldn't save the setting" })
        }
    },
}
