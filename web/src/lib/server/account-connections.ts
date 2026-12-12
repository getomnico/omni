import type { Logger } from '$lib/server/logger'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { serviceCredentialsRepository } from '$lib/server/repositories/service-credentials'
import { getOAuthConfigForSource, isProviderConfigured } from '$lib/server/oauth/connectorOAuth'

/** An org source the user can act on as themselves once they connect their own account. */
export type AccountConnection = {
    sourceId: string
    sourceType: string
    sourceName: string
    connected: boolean
    principalEmail: string | null
}

export async function loadAccountConnections(
    userId: string,
    logger: Logger,
): Promise<AccountConnection[]> {
    const orgSources = (await sourcesRepository.getOrgWide()).filter((source) => source.isActive)
    const connections = await Promise.all(
        orgSources.map(async (source): Promise<AccountConnection | null> => {
            try {
                const oauth = await getOAuthConfigForSource(source)
                // Only sources whose tools can act as the user: their connector
                // asks for write scopes on the user's own account.
                if (!oauth || (oauth.scopes[source.sourceType]?.write.length ?? 0) === 0) {
                    return null
                }
                if (!(await isProviderConfigured(oauth.provider, oauth))) return null
                const credential = await serviceCredentialsRepository.getByUserAndSource(
                    source.id,
                    userId,
                )
                return {
                    sourceId: source.id,
                    sourceType: source.sourceType,
                    sourceName: source.name,
                    connected: credential !== null,
                    principalEmail: credential?.principalEmail ?? null,
                }
            } catch (err) {
                logger.warn('Failed to load the account connection for a source', {
                    sourceId: source.id,
                    err,
                })
                return null
            }
        }),
    )
    return connections
        .filter((connection): connection is AccountConnection => connection !== null)
        .sort((a, b) => a.sourceName.localeCompare(b.sourceName))
}
