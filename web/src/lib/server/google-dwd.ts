import { error } from '@sveltejs/kit'
import { getConfig } from '$lib/server/config'
import { SourceType } from '$lib/types'

const GOOGLE_SOURCE_TYPES: ReadonlySet<string> = new Set([
    SourceType.GOOGLE_DRIVE,
    SourceType.GMAIL,
    SourceType.GOOGLE_CHAT,
])

const DWD_DISABLED_MESSAGE =
    'Domain-wide delegation is turned off. Users connect their own Google accounts.'

interface ConnectorDwdInfo {
    source_type: string
    manifest?: { domain_wide_delegation?: boolean }
}

export function isGoogleSourceType(sourceType: string): boolean {
    return GOOGLE_SOURCE_TYPES.has(sourceType)
}

export function isGoogleDwdEnabled(connectors: ConnectorDwdInfo[]): boolean {
    return !connectors.some(
        (connector) =>
            isGoogleSourceType(connector.source_type) &&
            connector.manifest?.domain_wide_delegation === false,
    )
}

export async function requireGoogleDwd(): Promise<void> {
    const response = await fetch(`${getConfig().services.connectorManagerUrl}/connectors`)
    if (!response.ok) {
        throw error(502, 'Could not check whether domain-wide delegation is available')
    }
    const connectors = (await response.json()) as ConnectorDwdInfo[]
    if (!isGoogleDwdEnabled(connectors)) {
        throw error(403, DWD_DISABLED_MESSAGE)
    }
}
