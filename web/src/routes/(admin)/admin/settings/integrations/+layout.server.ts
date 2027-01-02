import { serviceFetch } from '$lib/server/service-secret'
import { error } from '@sveltejs/kit'
import { requireAdmin } from '$lib/server/authHelpers'
import { hasUserLogin } from '$lib/user-login'
import { getConfig } from '$lib/server/config'
import type { ConnectorDeployment } from '$lib/connector-enablement'
import {
    fetchConnectorDeployment,
    fetchConnectorRunState,
    type ConnectorRunState,
} from '$lib/server/connector-catalog'
import { loadConnectorSetupForSourceType } from '$lib/server/connector-setup'
import { sourcesRepository } from '$lib/server/repositories/sources'
import type { Source, SyncRun } from '$lib/server/db/schema'
import { getOAuthApp } from '$lib/server/oauth/appStatus'
import { getOAuthConfigForSource } from '$lib/server/oauth/connectorOAuth'
import { fetchToolConnectors, getSourceTools } from '$lib/server/sources/tools'
import type { LayoutServerLoad } from './$types.js'

interface ConnectorManagerSourceOverview {
    source: Record<string, unknown>
    health: 'healthy' | 'unhealthy'
    sync_runs: Record<string, string | number | null>[]
    has_write_tools: boolean
}

function mapSource(source: Record<string, unknown>): Source {
    return {
        id: source.id as string,
        name: source.name as string,
        sourceType: source.source_type as string,
        integrationType: (source.integration_type as string | undefined) ?? 'connector',
        config: source.config,
        isActive: source.is_active as boolean,
        isDeleted: source.is_deleted as boolean,
        scope: source.scope as string,
        userFilterMode: source.user_filter_mode as string,
        userWhitelist: source.user_whitelist,
        userBlacklist: source.user_blacklist,
        createdAt: new Date(source.created_at as string),
        updatedAt: new Date(source.updated_at as string),
        createdBy: source.created_by as string,
        syncIntervalSeconds: source.sync_interval_seconds as number | null,
    }
}

function mapSyncRun(run: Record<string, string | number | null>): SyncRun {
    return {
        id: run.id as string,
        sourceId: run.source_id as string,
        syncType: run.sync_type as string,
        startedAt: new Date(run.started_at as string),
        completedAt: run.completed_at ? new Date(run.completed_at as string) : null,
        status: run.status as string,
        documentsScanned: run.documents_scanned as number | null,
        documentsProcessed: run.documents_processed as number | null,
        documentsUpdated: run.documents_updated as number | null,
        errorMessage: run.error_message as string | null,
        createdAt: new Date(run.created_at as string),
        updatedAt: new Date(run.updated_at as string),
    }
}

export const load: LayoutServerLoad = async ({ params, locals }) => {
    const { user } = requireAdmin(locals)

    if (!params.sourceId) {
        return {
            source: null,
            health: 'healthy' as const,
            syncRuns: [],
            hasWriteTools: false,
            documentCount: null,
            connectorRunState: null,
            connector: null,
            connectorDeployment: null,
            oauthApp: null,
            tools: null,
            ownOAuthApp: false,
        }
    }

    // Sync health/run filtering belongs to connector-manager because it owns the
    // scheduler circuit-breaker semantics. Fetching sync_runs directly here can
    // drift from connector-manager's rules for manual runs, cancelled runs, and
    // realtime sync noise.
    const config = getConfig()
    const overviewResponse = await serviceFetch(
        `${config.services.connectorManagerUrl}/sources/${params.sourceId}`,
    )

    if (!overviewResponse.ok) {
        return {
            source: null,
            health: 'healthy' as const,
            syncRuns: [],
            hasWriteTools: false,
            documentCount: null,
            connectorRunState: null,
            connector: null,
            connectorDeployment: null,
            oauthApp: null,
            tools: null,
            ownOAuthApp: false,
        }
    }

    const [overview, documentCount, connectorRunState, connectorDeployment] = await Promise.all([
        overviewResponse.json() as Promise<ConnectorManagerSourceOverview>,
        sourcesRepository.getDocumentCount(params.sourceId),
        fetchConnectorRunState().catch((err): ConnectorRunState | null => {
            // The page still works without it; the source just shows no waiting state.
            locals.logger.warn('Failed to check whether the connector is running', err)
            return null
        }),
        fetchConnectorDeployment().catch((err): ConnectorDeployment | null => {
            locals.logger.warn('Failed to read how connectors are deployed', err)
            return null
        }),
    ])
    const source = mapSource(overview.source)
    if (hasUserLogin(source)) throw error(404, 'Source not found')
    const [oauthApp, tools, connector] = await Promise.all([
        getOAuthApp(source),
        fetchToolConnectors()
            .then((connectors) => getSourceTools(connectors, source, user.id))
            .catch((err) => {
                // The rest of the page still works without the tools.
                locals.logger.warn('Failed to load the tools for this source', err)
                return null
            }),
        connectorDeployment
            ? loadConnectorSetupForSourceType(source.sourceType)
                  .then((setup) => setup.info)
                  .catch((err) => {
                      locals.logger.warn('Failed to load the connector for this source', err)
                      return null
                  })
            : null,
    ])

    const ownOAuthApp = tools?.signIn
        ? Boolean((await getOAuthConfigForSource(source))?.client_config_provider_template)
        : false

    return {
        source,
        oauthApp,
        tools,
        ownOAuthApp,
        health: overview.health,
        syncRuns: overview.sync_runs.map(mapSyncRun),
        hasWriteTools: overview.has_write_tools,
        documentCount,
        connectorRunState,
        connector,
        connectorDeployment,
    }
}
