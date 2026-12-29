import { loadConnectorCatalog } from '$lib/server/connector-setup'
import { sourcesRepository } from '$lib/server/repositories/sources'
import type { Source } from '$lib/server/db/schema'
import type { Logger } from '$lib/server/logger'
import {
    coveredSourceTypes,
    orgSourceCoversUser,
    type ConnectorSetupInfo,
} from '$lib/connector-setup'
import { supportsDataSync } from '$lib/types'
import type { OrgProvidedApp, PersonalConnectorOffer } from '$lib/personal-connections'

export type { OrgProvidedApp, PersonalConnectorOffer }

export interface PersonalConnectorOffers {
    orgSources: Source[]
    availableToConnect: PersonalConnectorOffer[]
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
    try {
        const catalog = await loadConnectorCatalog()
        connectors = catalog.connectors
        configuredProviders = catalog.configuredProviders
    } catch (err) {
        logger.warn('Failed to load the connector catalog', err)
    }

    const connectedTypes = new Set(userSources.map((source) => source.sourceType))
    const availableToConnect = connectors.flatMap((connector) => {
        if (!connector.individual.available) return []
        if (!connector.oauthProvider || !configuredProviders.has(connector.oauthProvider)) return []
        const covered = coveredSourceTypes(connector.personalSourceTypes, orgSources, email)
        const connectable = connector.personalSourceTypes.filter(
            (sourceType) => !covered.includes(sourceType) && !connectedTypes.has(sourceType),
        )
        if (connectable.length === 0) return []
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
    const providedByOrgMap = new Map<
        string,
        { name: string; description: string | undefined; sourceType: string }
    >()
    for (const source of orgSources) {
        if (!orgSourceCoversUser(source, email)) continue
        const key = connectorIdBySourceType.get(source.sourceType) ?? source.id
        if (providedByOrgMap.has(key)) continue
        providedByOrgMap.set(key, {
            name: connectorNameBySourceType.get(source.sourceType) ?? source.name,
            description: connectorDescriptionBySourceType.get(source.sourceType),
            sourceType: source.sourceType,
        })
    }
    const providedByOrg = [...providedByOrgMap].map(([id, value]) => ({ id, ...value }))
    providedByOrg.sort((a, b) => a.name.localeCompare(b.name))

    return { orgSources, availableToConnect, providedByOrg, connectorNameBySourceType }
}
