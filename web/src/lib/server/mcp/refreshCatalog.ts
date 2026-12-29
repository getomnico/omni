import { getConfig } from '$lib/server/config'
import { logger } from '$lib/server/logger'
import { serviceFetch } from '$lib/server/service-secret'

// Connector Manager otherwise picks up a new or edited server only on its
// periodic reconcile, minutes later.
export async function refreshRemoteMcpCatalog(sourceId: string): Promise<void> {
    const url = `${getConfig().services.connectorManagerUrl}/remote-mcp/${sourceId}/refresh`
    try {
        const response = await serviceFetch(url, {
            method: 'POST',
            signal: AbortSignal.timeout(30_000),
        })
        if (!response.ok) {
            logger.warn(`Remote MCP catalog refresh failed for ${sourceId}: ${response.status}`)
        }
    } catch (err) {
        logger.warn(`Remote MCP catalog refresh failed for ${sourceId}: ${err}`)
    }
}
