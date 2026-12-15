import { compareConnectorsForDisplay } from '$lib/connector-setup'
import { isLlmProviderType } from '$lib/llm-providers'
import { loadConnectorCatalog } from '$lib/server/connector-setup'
import { listActiveProviders, listAllActiveModels } from '$lib/server/db/model-providers'
import { callbackUrl } from '$lib/server/oauth/connectorOAuth'
import { sourcesRepository } from '$lib/server/repositories/sources'
import type { Source, SyncRun } from '$lib/server/db/schema'
import {
    CORE_SETUP_STEP_IDS,
    type AppsStepData,
    type ConnectedAppSync,
    type ModelsStepData,
} from '$lib/setup/core-steps'
import { supportsDataSync } from '$lib/types'
import type { SetupStepDefinition } from './types'

async function orgSyncSources(): Promise<Source[]> {
    return (await sourcesRepository.getOrgWide()).filter((source) =>
        supportsDataSync(source.integrationType),
    )
}

function syncOf(run: SyncRun | undefined): ConnectedAppSync {
    if (!run) return { state: 'waiting' }
    switch (run.status) {
        case 'running':
            return { state: 'running' }
        case 'completed':
            return {
                state: 'completed',
                completedAt: run.completedAt ?? run.updatedAt,
                documentsProcessed: run.documentsProcessed,
            }
        case 'failed':
            return { state: 'failed' }
        case 'cancelled':
            return { state: 'cancelled' }
        default:
            throw new Error(`Unknown sync run status: ${run.status}`)
    }
}

const modelsStep: SetupStepDefinition = {
    id: CORE_SETUP_STEP_IDS.MODELS,
    audience: 'admin',
    label: 'Models',
    title: 'Add a model provider',
    description: 'Omni needs at least one model to answer questions.',
    order: 10,
    optional: false,
    status: async () => ({ applies: true, done: (await listActiveProviders()).length > 0 }),
    load: async (): Promise<ModelsStepData> => {
        const [providers, models] = await Promise.all([
            listActiveProviders(),
            listAllActiveModels(),
        ])
        const defaultModel = models.find((model) => model.isDefault)
        return {
            providers: providers.flatMap((provider) =>
                isLlmProviderType(provider.providerType)
                    ? [
                          {
                              id: provider.id,
                              name: provider.name,
                              providerType: provider.providerType,
                              modelCount: models.filter(
                                  (model) => model.modelProviderId === provider.id,
                              ).length,
                          },
                      ]
                    : [],
            ),
            defaultModel: defaultModel
                ? {
                      displayName: defaultModel.displayName,
                      providerName: defaultModel.providerName,
                  }
                : null,
        }
    },
}

const appsStep: SetupStepDefinition = {
    id: CORE_SETUP_STEP_IDS.APPS,
    audience: 'admin',
    label: 'Apps',
    title: 'Connect your apps',
    description: 'Bring in Google Drive, Slack, Confluence and others.',
    order: 20,
    optional: false,
    status: async () => ({ applies: true, done: (await orgSyncSources()).length > 0 }),
    load: async (): Promise<AppsStepData> => {
        const [catalog, sources] = await Promise.all([loadConnectorCatalog(), orgSyncSources()])
        const latestRuns = await sourcesRepository.getLatestSyncRunsForSourceIds(
            sources.map((source) => source.id),
        )
        // Windshift is a personal OAuth source. Users connect it on the personal Integrations page.
        const connectors = catalog.connectors
            .filter((connector) => connector.id !== 'windshift')
            .sort(compareConnectorsForDisplay)
        const google = connectors.find((connector) => connector.id === 'google')
        return {
            connectors,
            connected: sources.map((source) => ({
                sourceId: source.id,
                name: source.name,
                connectorId:
                    connectors.find((connector) =>
                        connector.sourceTypes.includes(source.sourceType),
                    )?.id ?? null,
                sync: syncOf(latestRuns.get(source.id)),
            })),
            googleDwdEnabled: google?.org.available ?? false,
            googleAdsOAuthConfigured: catalog.configuredProviders.has('google_ads'),
            oauthRedirectUri: callbackUrl(),
        }
    },
}

export const coreSetupSteps: SetupStepDefinition[] = [modelsStep, appsStep]
