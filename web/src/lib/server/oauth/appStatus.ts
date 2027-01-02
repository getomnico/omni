import { IntegrationType, SourceType } from '$lib/types'
import type { OAuthAppStatus } from '$lib/types/oauth-app'
import { fetchConnectorCatalog } from '../connector-catalog'
import type { Source } from '../db/schema'
import { createLogger } from '../logger'
import {
    clientConfigProviderForSource,
    getOAuthConfigForSource,
    isAutoManagedOAuthProvider,
    isStoredClientUsable,
    loadStoredClientConfig,
    registersWithoutAdmin,
    type OAuthManifestConfig,
} from './connectorOAuth'

const logger = createLogger('oauth-app-status')

export type OAuthAppSource = Pick<
    Source,
    'id' | 'name' | 'sourceType' | 'integrationType' | 'config'
>

/** The settings page where an admin adds the app stored under this key. */
export function oauthAppSettingsHref(clientConfigProvider: string): string {
    return `/admin/settings/integrations?tab=oauth&provider=${encodeURIComponent(clientConfigProvider)}`
}

/**
 * The OAuth app that people need to sign in to this source. Null when no admin
 * has to add one: the source has no sign-in, or Omni registers the app itself.
 */
export async function getOAuthApp(source: OAuthAppSource): Promise<OAuthAppStatus | null> {
    return orCheckFailed(source.sourceType, async () => {
        if (source.integrationType === IntegrationType.REMOTE_MCP) {
            const oauth = await getOAuthConfigForSource(source)
            if (!oauth) throw new Error('No OAuth settings for this MCP server')
            return appStatus(oauth, source.name, `/admin/settings/mcp/${source.id}`)
        }
        if (!signInIsOn(source)) return null
        return connectorAppStatus(source.sourceType, source.id)
    })
}

/** The same check before a source exists. Only for apps that all sources share. */
export async function getOAuthAppForSourceType(
    sourceType: SourceType,
): Promise<OAuthAppStatus | null> {
    return orCheckFailed(sourceType, () => connectorAppStatus(sourceType, null))
}

async function orCheckFailed(
    sourceType: string,
    check: () => Promise<OAuthAppStatus | null>,
): Promise<OAuthAppStatus | null> {
    try {
        return await check()
    } catch (err) {
        logger.warn(`Failed to check the OAuth app for ${sourceType}`, err)
        return { state: 'check_failed' }
    }
}

/** Snowflake uses sign-in only for its MCP tools, which an admin turns on. */
function signInIsOn(source: OAuthAppSource): boolean {
    if (source.sourceType !== SourceType.SNOWFLAKE) return true
    return (source.config as Record<string, unknown>).mcp_enabled === true
}

async function connectorAppStatus(
    sourceType: string,
    sourceId: string | null,
): Promise<OAuthAppStatus | null> {
    const entry = (await fetchConnectorCatalog()).find((item) => item.source_type === sourceType)
    const oauth = entry?.manifest.oauth
    if (!entry || !oauth || !hasSignIn(oauth, sourceType)) return null

    const provider = sourceId ? clientConfigProviderForSource(oauth, sourceId) : oauth.provider
    return appStatus(
        { ...oauth, client_config_provider: provider },
        entry.manifest.display_name,
        oauthAppSettingsHref(provider),
    )
}

/** A connector can list scopes for only some of its source types, as Google does. */
function hasSignIn(oauth: OAuthManifestConfig, sourceType: string): boolean {
    return Object.keys(oauth.scopes).length === 0 || sourceType in oauth.scopes
}

async function appStatus(
    oauth: OAuthManifestConfig,
    displayName: string,
    settingsHref: string,
): Promise<OAuthAppStatus | null> {
    if (registersWithoutAdmin(oauth)) return null

    const stored = await loadStoredClientConfig(oauth.provider, oauth)
    // A registration that worked removes the attempt time. If it's still there, the
    // token was refused, and the admin has to enter a new one.
    const canRegister =
        isAutoManagedOAuthProvider(oauth) &&
        Boolean(stored.oauth_registration_initial_access_token) &&
        !stored.oauth_registration_attempted_at
    return isStoredClientUsable(stored, oauth) || canRegister
        ? { state: 'ready', settingsHref }
        : { state: 'missing', displayName, settingsHref }
}
