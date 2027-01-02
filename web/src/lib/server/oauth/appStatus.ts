import type { Source } from '../db/schema'
import { createLogger } from '../logger'
import {
    getOAuthConfigForSource,
    isAutoManagedOAuthProvider,
    isClientConfigComplete,
    loadStoredClientConfig,
    tokenEndpointAuthMethodForConfig,
} from './connectorOAuth'
import type { OAuthAppStatus } from '$lib/types/oauth-app'

const logger = createLogger('oauth-app-status')

/** Source types whose settings page shows the prompt. None of them support DCR. */
const PROMPT_SOURCE_TYPES: ReadonlySet<string> = new Set(['hubspot'])

export function showsOAuthAppPrompt(sourceType: string): boolean {
    return PROMPT_SOURCE_TYPES.has(sourceType)
}

/** Whether people can sign in to this source, or an admin must add the OAuth app first. */
export async function getOAuthAppStatus(source: Source): Promise<OAuthAppStatus> {
    try {
        const manifest = await getOAuthConfigForSource(source)
        // A catalog that cannot be read also gives no manifest, so this is not "no app".
        if (!manifest) {
            logger.warn(`No OAuth manifest for source ${source.id}`)
            return { state: 'check_failed' }
        }

        const stored = await loadStoredClientConfig(manifest.provider, manifest)
        const complete = isClientConfigComplete(
            stored,
            tokenEndpointAuthMethodForConfig(stored, manifest),
        )
        const registersItself =
            isAutoManagedOAuthProvider(manifest) &&
            (!manifest.registration_requires_initial_access_token ||
                Boolean(stored.oauth_registration_initial_access_token))
        if (complete || registersItself) return { state: 'ready' }

        return {
            state: 'missing',
            provider: manifest.client_config_provider || manifest.provider,
        }
    } catch (err) {
        logger.warn(`Failed to check the OAuth app for source ${source.id}`, err)
        return { state: 'check_failed' }
    }
}
