import { loadConnectorCatalog } from '$lib/server/connector-setup'
import { sourcesRepository } from '$lib/server/repositories/sources'
import type { Source } from '$lib/server/db/schema'
import type { Logger } from '$lib/server/logger'
import { oauthAppSettingsHref } from '$lib/server/oauth/appStatus'
import {
    coveredSourceTypes,
    orgSourceCoversUser,
    type ConnectorSetupInfo,
} from '$lib/connector-setup'
import { supportsDataSync } from '$lib/types'
import type { OAuthAppStatus } from '$lib/types/oauth-app'
import type { OrgProvidedApp, PersonalConnectorOffer } from '$lib/personal-connections'

export type { OrgProvidedApp, PersonalConnectorOffer }

export interface PersonalConnectorOffers {
    orgSources: Source[]
    availableToConnect: PersonalConnectorOffer[]
    /** Apps that an admin must add before this person can connect. */
    missingOAuthApps: OAuthAppStatus[]
    providedByOrg: OrgProvidedApp[]
    connectorNameBySourceType: Map<string, string>
}

/**
 * What a person can connect on their own, and what the organization already
 * connected for them. `userSources` are their own syncable sources.
 */
export async function loadPersonalConnectorOffers({
    email,
    userSources,
    logger,
}: {
    email: string
    userSources: Source[]
    logger: Logger
}): Promise<PersonalConnectorOffers> {
    const orgSources = (await sourcesRepository.getOrgWide()).filter((source) =>
        supportsDataSync(source.integrationType),
    )

    let connectors: ConnectorSetupInfo[] = []
    let configuredProviders = new Set<string>()
    const missingOAuthApps: OAuthAppStatus[] = []
    try {
        const catalog = await loadConnectorCatalog()
        connectors = catalog.connectors
        configuredProviders = catalog.configuredProviders
    } catch (err) {
        logger.warn('Failed to load the connector catalog', err)
        missingOAuthApps.push({ state: 'check_failed' })
    }

    const connectedTypes = new Set(userSources.map((source) => source.sourceType))
    const availableToConnect = connectors.flatMap((connector) => {
        if (!connector.individual.available) return []
        if (!connector.oauthProvider) return []
        const covered = coveredSourceTypes(connector.personalSourceTypes, orgSources, email)
        const connectable = connector.personalSourceTypes.filter(
            (sourceType) => !covered.includes(sourceType) && !connectedTypes.has(sourceType),
        )
        if (connectable.length === 0) return []
        if (!configuredProviders.has(connector.oauthProvider)) {
            missingOAuthApps.push({
                state: 'missing',
                displayName: connector.name,
                settingsHref: oauthAppSettingsHref(connector.oauthProvider),
            })
            return []
        }
        return [
            {
                id: connector.id,
                name: connector.name,
                description: connector.description,
                running: connector.running,
                connectableSourceTypes: connectable,
                coveredSourceTypes: covered,
                connectedSourceTypes: connector.personalSourceTypes.filter((sourceType) =>
                    connectedTypes.has(sourceType),
                ),
            },
        ]
    })

    const connectorNameBySourceType = new Map(
        connectors.flatMap((connector) =>
            connector.sourceTypes.map((sourceType) => [sourceType, connector.name] as const),
        ),
    )
    const connectorIdBySourceType = new Map(
        connectors.flatMap((connector) =>
            connector.sourceTypes.map((sourceType) => [sourceType, connector.id] as const),
        ),
    )
    const connectorDescriptionBySourceType = new Map(
        connectors.flatMap((connector) =>
            connector.sourceTypes.map((sourceType) => [sourceType, connector.description] as const),
        ),
    )
    const providedByOrgMap = new Map<string, Omit<OrgProvidedApp, 'id'>>()
    for (const source of orgSources) {
        if (!orgSourceCoversUser(source, email)) continue
        const key = connectorIdBySourceType.get(source.sourceType) ?? source.id
        const app = providedByOrgMap.get(key)
        if (app) {
            app.sourceIds.push(source.id)
            continue
        }
        providedByOrgMap.set(key, {
            name: connectorNameBySourceType.get(source.sourceType) ?? source.name,
            description: connectorDescriptionBySourceType.get(source.sourceType),
            sourceType: source.sourceType,
            sourceIds: [source.id],
        })
    }
    const providedByOrg = [...providedByOrgMap].map(([id, value]) => ({ id, ...value }))
    providedByOrg.sort((a, b) => a.name.localeCompare(b.name))

    return {
        orgSources,
        availableToConnect,
        missingOAuthApps,
        providedByOrg,
        connectorNameBySourceType,
    }
}
