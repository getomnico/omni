import { getConfig } from '$lib/server/config'
import { getAllConnectorConfigsPublic } from '$lib/server/db/connector-configs'
import { sourcesRepository } from '$lib/server/repositories/sources'
import {
    isAutoManagedOAuthProvider,
    isClientConfigComplete,
    tokenEndpointAuthMethodForConfig,
    type OAuthManifestConfig,
} from '$lib/server/oauth/connectorOAuth'
import {
    groupConnectors,
    type ConnectorManifestEntry,
    type ConnectorSetupInfo,
} from '$lib/connector-setup'
import { IntegrationType } from '$lib/types'

export interface ConnectorCatalog {
    connectors: ConnectorSetupInfo[]
    /// OAuth providers whose app is ready, so people can connect through it.
    configuredProviders: Set<string>
}

interface RawConnector extends ConnectorManifestEntry {
    manifest?: ConnectorManifestEntry['manifest'] & {
        integration_type?: string
        oauth?: OAuthManifestConfig | null
    }
}

export async function loadConnectorCatalog(): Promise<ConnectorCatalog> {
    const response = await fetch(`${getConfig().services.connectorManagerUrl}/connectors`)
    if (!response.ok) throw new Error(`Connector manager returned ${response.status}`)
    const raw = (await response.json()) as RawConnector[]
    const entries = raw.filter(
        (entry) => entry.manifest?.integration_type !== IntegrationType.REMOTE_MCP,
    )

    const savedConfigs = new Map(
        (await getAllConnectorConfigsPublic()).map((row) => [row.provider, row.config]),
    )
    const configuredProviders = new Set<string>()
    for (const entry of entries) {
        const oauth = entry.manifest?.oauth
        if (!oauth) continue
        const saved = savedConfigs.get(oauth.provider)
        const method = tokenEndpointAuthMethodForConfig(saved, oauth)
        if (isAutoManagedOAuthProvider(oauth) || isClientConfigComplete(saved, method)) {
            configuredProviders.add(oauth.provider)
        }
    }

    return { connectors: groupConnectors(entries), configuredProviders }
}

export async function loadConnectorSetupForSourceType(
    sourceType: string,
): Promise<{ info: ConnectorSetupInfo | null; oauthConfigured: boolean }> {
    const catalog = await loadConnectorCatalog()
    const info = catalog.connectors.find((connector) => connector.sourceTypes.includes(sourceType))
    return {
        info: info ?? null,
        oauthConfigured: info?.oauthProvider
            ? catalog.configuredProviders.has(info.oauthProvider)
            : false,
    }
}

export async function countIndividualConnections(sourceTypes: string[]): Promise<number> {
    const rows = await sourcesRepository.getUserScopeBySourceTypes(sourceTypes)
    return new Set(rows.filter((row) => row.isActive).map((row) => row.createdBy)).size
}
