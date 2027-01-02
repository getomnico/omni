import { askAdminToAddOAuthApp } from '$lib/oauth/app-message'
import { AccessMode } from '$lib/types'
import type { UserLogin } from '$lib/user-login'

/// Rules for how a connector can be set up. A source is either
/// organization-wide (`scope = 'org'`) or individual (`scope = 'user'`), and a
/// connector can have both at once. These helpers hold no state, so the admin
/// page, the member page and the OAuth start route all apply the same rules.

export type SetupMode = 'org' | 'individual'

export type SetupOffer = { available: true } | { available: false; reason: string }

export interface ConnectorManifestEntry {
    source_type: string
    /// False when the connector's container isn't running yet.
    running?: boolean
    manifest?: {
        connector_id?: string
        display_name?: string
        description?: string | null
        source_types?: string[]
        access_modes?: AccessMode[]
        oauth?: {
            provider: string
            identity_scopes?: string[]
            scopes: Record<string, { read?: string[] } | undefined>
            client_config_provider_template?: string | null
        } | null
        user_login?: UserLogin | null
    }
}

export interface ConnectorSetupInfo {
    id: string
    name: string
    description: string
    sourceTypes: string[]
    /// Source types a person gets when they connect their own account.
    personalSourceTypes: string[]
    oauthProvider: string | null
    /// Scopes the OAuth app must allow for individual connections.
    oauthScopes: string[]
    running: boolean
    org: SetupOffer
    individual: SetupOffer
    /// Users can connect with a login of the app itself, if an admin allows it.
    /// Null where they sign in through OAuth.
    userLogin: UserLogin | null
}

export interface CoverageSource {
    sourceType: string
    scope: string
    isActive: boolean
    isDeleted: boolean
    userFilterMode: string
    userWhitelist: unknown
    userBlacklist: unknown
}

export function connectorKey(entry: ConnectorManifestEntry): string {
    return entry.manifest?.connector_id ?? entry.source_type
}

export function offersOrgWide(entry: ConnectorManifestEntry): boolean {
    const modes = entry.manifest?.access_modes
    // No listed modes means the connector doesn't restrict them.
    return !modes?.length || modes.includes(AccessMode.ORG_WIDE)
}

/// A user-scope source only syncs correctly when the connector says so, so
/// an unrestricted (empty) mode list does not count.
export function offersIndividual(entry: ConnectorManifestEntry): boolean {
    const manifest = entry.manifest
    if (!manifest?.oauth?.provider) return false
    if (manifest.oauth.client_config_provider_template) return false
    return manifest.access_modes?.includes(AccessMode.PER_USER) ?? false
}

export function describeConnector(
    id: string,
    entries: ConnectorManifestEntry[],
): ConnectorSetupInfo {
    const first = entries[0]
    const name = first.manifest?.display_name ?? id
    const sourceTypes = [...new Set(entries.map((entry) => entry.source_type))]
    const oauthScopesByType = first.manifest?.oauth?.scopes ?? {}

    const personalSourceTypes = entries
        .filter(offersIndividual)
        .map((entry) => entry.source_type)
        .filter(
            (sourceType) =>
                Object.keys(oauthScopesByType).length === 0 || sourceType in oauthScopesByType,
        )

    const oauthScopes = [
        ...new Set([
            ...(first.manifest?.oauth?.identity_scopes ?? []),
            ...personalSourceTypes.flatMap(
                (sourceType) => oauthScopesByType[sourceType]?.read ?? [],
            ),
        ]),
    ]

    const org: SetupOffer = entries.every(offersOrgWide)
        ? { available: true }
        : {
              available: false,
              reason: 'Organization-wide setup is turned off for this workspace.',
          }
    const individual: SetupOffer =
        personalSourceTypes.length > 0
            ? { available: true }
            : {
                  available: false,
                  reason: `${name} doesn't support individual connections yet.`,
              }

    return {
        id,
        name,
        description: first.manifest?.description ?? '',
        sourceTypes,
        personalSourceTypes,
        oauthProvider: first.manifest?.oauth?.provider ?? null,
        oauthScopes,
        running: entries.every((entry) => entry.running !== false),
        org,
        individual,
        // A login makes one source, so the connector can only have one type.
        userLogin:
            personalSourceTypes.length === 0 && sourceTypes.length === 1
                ? (first.manifest?.user_login ?? null)
                : null,
    }
}

export function groupConnectors(entries: ConnectorManifestEntry[]): ConnectorSetupInfo[] {
    const groups = new Map<string, ConnectorManifestEntry[]>()
    for (const entry of entries) {
        const key = connectorKey(entry)
        groups.set(key, [...(groups.get(key) ?? []), entry])
    }
    return [...groups].map(([id, group]) => describeConnector(id, group))
}

function stringList(value: unknown): string[] {
    const parsed: unknown = typeof value === 'string' ? JSON.parse(value) : value
    if (!Array.isArray(parsed)) return []
    return parsed.filter((item): item is string => typeof item === 'string')
}

function normalizeEmail(email: string): string {
    return email.trim().toLowerCase()
}

/// Mirrors the connectors' own `should_index_user`: filters match by email
/// address, not by group.
export function filterIncludesUser(source: CoverageSource, email: string): boolean {
    const target = normalizeEmail(email)
    switch (source.userFilterMode) {
        case 'whitelist':
            return stringList(source.userWhitelist).some((item) => normalizeEmail(item) === target)
        case 'blacklist':
            return !stringList(source.userBlacklist).some((item) => normalizeEmail(item) === target)
        default:
            return true
    }
}

export function orgSourceCoversUser(source: CoverageSource, email: string): boolean {
    return (
        source.scope === 'org' &&
        source.isActive &&
        !source.isDeleted &&
        filterIncludesUser(source, email)
    )
}

export function coveredSourceTypes(
    personalSourceTypes: string[],
    sources: CoverageSource[],
    email: string,
): string[] {
    return personalSourceTypes.filter((sourceType) =>
        sources.some(
            (source) => source.sourceType === sourceType && orgSourceCoversUser(source, email),
        ),
    )
}

export type ConnectBlock = {
    kind: 'not_offered' | 'not_configured' | 'covered'
    message: string
}

/// Why a person can't start an individual connection for these source types,
/// or null when they can.
export function individualConnectBlock(params: {
    requestedSourceTypes: string[]
    info: ConnectorSetupInfo | null
    oauthConfigured: boolean
    orgSources: CoverageSource[]
    email: string
}): ConnectBlock | null {
    const { requestedSourceTypes, info, oauthConfigured, orgSources, email } = params
    if (
        !info ||
        !info.individual.available ||
        requestedSourceTypes.some((sourceType) => !info.personalSourceTypes.includes(sourceType))
    ) {
        return {
            kind: 'not_offered',
            message: 'This connector does not support individual connections.',
        }
    }
    if (!oauthConfigured) {
        return {
            kind: 'not_configured',
            message: askAdminToAddOAuthApp(info.name),
        }
    }
    if (coveredSourceTypes(requestedSourceTypes, orgSources, email).length > 0) {
        return {
            kind: 'covered',
            message: 'Your organization already provides this connection for you.',
        }
    }
    return null
}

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

/// Orders connectors the way the admin integrations page lists them.
export function compareConnectorsForDisplay(a: { id: string }, b: { id: string }): number {
    const rank = (id: string) => {
        const index = CONNECTOR_DISPLAY_ORDER.indexOf(id)
        return index === -1 ? CONNECTOR_DISPLAY_ORDER.length : index
    }
    return rank(a.id) - rank(b.id) || a.id.localeCompare(b.id)
}
