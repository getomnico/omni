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

/** Whether people can sign in to this source, or an admin must add the OAuth app first. */
export async function getOAuthAppStatus(source: Source): Promise<OAuthAppStatus> {
    try {
        const manifest = await getOAuthConfigForSource(source)
        // A catalog that cannot be read also gives no manifest, so this is not "no app".
        if (!manifest) return { state: 'check_failed' }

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
