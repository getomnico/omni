import { listOfferedConnectors } from '$lib/server/connector-catalog'
import { getAllConnectorConfigsPublic } from '$lib/server/db/connector-configs'
import {
    isAutoManagedOAuthProvider,
    isClientConfigComplete,
    tokenEndpointAuthMethodForConfig,
} from '$lib/server/oauth/connectorOAuth'
import { groupConnectors, type ConnectorSetupInfo } from '$lib/connector-setup'

export interface ConnectorCatalog {
    connectors: ConnectorSetupInfo[]
    /// OAuth providers whose app is ready, so people can connect through it.
    configuredProviders: Set<string>
}

export async function loadConnectorCatalog(): Promise<ConnectorCatalog> {
    const entries = await listOfferedConnectors()

    const savedConfigs = new Map(
        (await getAllConnectorConfigsPublic()).map((row) => [row.provider, row.config]),
    )
    const configuredProviders = new Set<string>()
    for (const entry of entries) {
        const oauth = entry.manifest.oauth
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
