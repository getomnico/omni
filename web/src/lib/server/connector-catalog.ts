import { getConfig } from '$lib/server/config'
import { getConnectorConfigPublic } from '$lib/server/db/connector-configs'
import type { OAuthManifestConfig } from '$lib/server/oauth/connectorOAuth'
import type { AccessMode, IntegrationType } from '$lib/types'

/// Every pull connector the connector manager knows, whether or not its
/// container runs. A running connector's entry comes from its live manifest;
/// a stopped built-in's from the catalog shipped with the release. One entry
/// per source type, like `/connectors`.
export interface ConnectorCatalogEntry {
    source_type: string
    running: boolean
    manifest: ConnectorSetupManifest
}

export interface ConnectorSetupManifest {
    connector_id: string
    display_name: string
    description: string | null
    integration_type: IntegrationType
    source_types: string[]
    access_modes: AccessMode[]
    oauth: OAuthManifestConfig | null
}

/// A catalog OAuth block may name `{base_url}` where the endpoints depend on
/// a server the admin enters in the UI (Windshift). The running connector
/// fills it in itself; for a stopped one we fill it from the saved config.
const BASE_URL_PLACEHOLDER = '{base_url}'

/// The connectors admins and members may set up: the catalog without the
/// ones this deployment hides. OAuth and other lookups for existing sources
/// use `fetchConnectorCatalog`, so hiding a connector never breaks a source
/// that already uses it.
export async function listOfferedConnectors(): Promise<ConnectorCatalogEntry[]> {
    const hidden = new Set(getConfig().connectors.hidden)
    return (await fetchConnectorCatalog()).filter(
        (entry) => !hidden.has(entry.manifest.connector_id),
    )
}

export async function fetchConnectorCatalog(): Promise<ConnectorCatalogEntry[]> {
    const { services } = getConfig()
    const response = await fetch(`${services.connectorManagerUrl}/connectors/catalog`)
    if (!response.ok) {
        throw new Error(`Connector manager returned ${response.status} for the connector catalog`)
    }
    const entries = (await response.json()) as ConnectorCatalogEntry[]

    const baseUrls = new Map<string, string | null>()
    for (const entry of entries) {
        const id = entry.manifest.connector_id
        if (entry.running || !needsBaseUrl(entry.manifest.oauth) || baseUrls.has(id)) continue
        baseUrls.set(id, await savedBaseUrl(id))
    }

    return entries.map((entry) => (entry.running ? entry : stoppedEntry(entry, baseUrls)))
}

function stoppedEntry(
    entry: ConnectorCatalogEntry,
    baseUrls: Map<string, string | null>,
): ConnectorCatalogEntry {
    const manifest = { ...entry.manifest }
    if (needsBaseUrl(manifest.oauth)) {
        const baseUrl = baseUrls.get(manifest.connector_id) ?? null
        manifest.oauth = baseUrl ? fillBaseUrl(manifest.oauth, baseUrl) : null
    }
    return { ...entry, manifest }
}

function needsBaseUrl(oauth: OAuthManifestConfig | null): oauth is OAuthManifestConfig {
    return oauth !== null && JSON.stringify(oauth).includes(BASE_URL_PLACEHOLDER)
}

function fillBaseUrl(oauth: OAuthManifestConfig, baseUrl: string): OAuthManifestConfig {
    const fill = (value: unknown): unknown => {
        if (typeof value === 'string') return value.split(BASE_URL_PLACEHOLDER).join(baseUrl)
        if (Array.isArray(value)) return value.map(fill)
        if (typeof value === 'object' && value !== null) {
            return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, fill(item)]))
        }
        return value
    }
    return fill(oauth) as OAuthManifestConfig
}

async function savedBaseUrl(connectorId: string): Promise<string | null> {
    const saved = await getConnectorConfigPublic(connectorId)
    const value = saved?.config.base_url
    if (typeof value !== 'string' || !value.trim()) return null
    return value.trim().replace(/\/+$/, '')
}

/// Source types whose connector isn't running. A source of one of these
/// types waits until the deployment starts the connector.
export async function fetchStoppedSourceTypes(): Promise<string[]> {
    return (await fetchConnectorCatalog())
        .filter((entry) => !entry.running)
        .map((entry) => entry.source_type)
}
