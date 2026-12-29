/// Helping people turn on a connector that this deployment doesn't run.

/// The documented way to apply a change to `.env`, run from the install directory.
export const COMPOSE_UP_COMMAND =
    'docker compose -f docker/docker-compose.yml --env-file .env up -d'

export interface ConnectorDeployment {
    /// Whether the deployment starts a stopped connector by itself.
    startsOnDemand: boolean
    /// The names in ENABLED_CONNECTORS on a Docker Compose install. Null on
    /// other deployments, which shouldn't be told Compose commands.
    composeConnectors: string[] | null
}

/// Compose profile names that differ from the connector's id.
const COMPOSE_PROFILES: Record<string, string> = { paperless_ngx: 'paperless' }

export function composeProfile(connectorId: string): string {
    return COMPOSE_PROFILES[connectorId] ?? connectorId
}

export function needsEnabling(
    connector: { running: boolean },
    deployment: ConnectorDeployment,
): boolean {
    return !connector.running && !deployment.startsOnDemand
}

export function enabledConnectorsLine(enabled: string[], connectorId: string): string {
    return `ENABLED_CONNECTORS=${[...new Set([...enabled, composeProfile(connectorId)])].join(',')}`
}
