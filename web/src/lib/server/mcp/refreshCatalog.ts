import { getConfig } from '$lib/server/config'
import { logger } from '$lib/server/logger'

// Connector Manager otherwise picks up a new or edited server only on its
// periodic reconcile, minutes later.
export async function refreshRemoteMcpCatalog(
    sourceId: string,
    fetchFn: typeof fetch,
): Promise<void> {
    const url = `${getConfig().services.connectorManagerUrl}/remote-mcp/${sourceId}/refresh`
    try {
        const response = await fetchFn(url, {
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
