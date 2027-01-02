import { fetchConnectorDeployment } from '$lib/server/connector-catalog'
import { getSourceTypeOwner } from '$lib/server/db/connectors'
import { hasSyncChoices, isSyncDisabledConfig } from '$lib/utils/sources'
import { getEmailProvider } from '$lib/server/email/factory'
import { compareConnectorsForDisplay } from '$lib/connector-setup'
import { isLlmProviderType } from '$lib/llm-providers'
import { loadConnectorCatalog } from '$lib/server/connector-setup'
import { listActiveProviders, listAllActiveModels } from '$lib/server/db/model-providers'
import { callbackUrl } from '$lib/server/oauth/connectorOAuth'
import { sourcesRepository } from '$lib/server/repositories/sources'
import type { Source, SyncRun } from '$lib/server/db/schema'
import {
    CORE_SETUP_STEP_IDS,
    type AccountsStepData,
    type AppsStepData,
    type ConnectedAppSync,
    type InviteStepData,
    type ModelsStepData,
} from '$lib/setup/core-steps'
import { getConfig } from '$lib/server/config'
import { userRepository } from '$lib/server/db/users'
import { loadPersonalConnectorOffers } from '$lib/server/personal-connections'
import { getOAuthAppForSourceType } from '$lib/server/oauth/appStatus'
import { SourceType, supportsDataSync } from '$lib/types'
import type { SetupStepContext, SetupStepDefinition } from './types'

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
    title: 'Connect a model provider',
    description:
        'Omni needs a model to answer questions. Connect the provider your team already uses.',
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
    label: 'Sources',
    title: 'Add sources',
    description: 'Add the apps your team works in, such as Google Drive, Slack and Confluence.',
    order: 20,
    optional: false,
    status: async () => ({ applies: true, done: (await orgSyncSources()).length > 0 }),
    load: async (): Promise<AppsStepData> => {
        const [catalog, sources, deployment] = await Promise.all([
            loadConnectorCatalog(),
            orgSyncSources(),
            fetchConnectorDeployment(),
        ])
        const latestRuns = await sourcesRepository.getLatestSyncRunsForSourceIds(
            sources.map((source) => source.id),
        )
        // Windshift is a personal OAuth source. Users connect it on the personal Integrations page.
        const connectors = catalog.connectors
            .filter((connector) => connector.id !== 'windshift')
            .sort(compareConnectorsForDisplay)
        // A push source is inactive only once it's revoked, so it's never started here.
        const pushed = new Set(
            (
                await Promise.all(
                    sources.map(async (source) =>
                        (await getSourceTypeOwner(source.sourceType))?.deliveryMode === 'push'
                            ? source.id
                            : null,
                    ),
                )
            ).filter((id) => id !== null),
        )
        const google = connectors.find((connector) => connector.id === 'google')
        return {
            connectors,
            deployment,
            connected: sources.map((source) => ({
                sourceId: source.id,
                name: source.name,
                connectorId:
                    connectors.find((connector) =>
                        connector.sourceTypes.includes(source.sourceType),
                    )?.id ?? null,
                sync: syncOf(latestRuns.get(source.id)),
                canStart:
                    !source.isActive &&
                    !deployment.startsOnDemand &&
                    !hasSyncChoices(source.sourceType) &&
                    !latestRuns.has(source.id) &&
                    !pushed.has(source.id) &&
                    !isSyncDisabledConfig(source.config),
            })),
            googleDwdEnabled: google?.org.available ?? false,
            googleAdsOAuthApp: await getOAuthAppForSourceType(SourceType.GOOGLE_ADS),
            oauthRedirectUri: callbackUrl(),
        }
    },
}

const inviteStep: SetupStepDefinition = {
    id: CORE_SETUP_STEP_IDS.INVITE,
    audience: 'admin',
    label: 'Users',
    title: 'Add users',
    description: 'Add the people who will use Omni.',
    order: 80,
    optional: true,
    status: async () => ({ applies: true, done: (await userRepository.getUserCount()) > 1 }),
    load: async (): Promise<InviteStepData> => ({
        appUrl: getConfig().app.publicUrl,
        emailEnabled: (await getEmailProvider()) !== null,
    }),
}

async function personalSyncSources(userId: string): Promise<Source[]> {
    return (await sourcesRepository.getByUserId(userId)).filter((source) =>
        supportsDataSync(source.integrationType),
    )
}

function waitsForDriveFolders(source: Source): boolean {
    const config = source.config
    return (
        typeof config === 'object' &&
        config !== null &&
        'index_scope' in config &&
        config.index_scope === 'pending'
    )
}

async function personalOffers(ctx: SetupStepContext, userSources: Source[]) {
    return loadPersonalConnectorOffers({
        email: ctx.user.email,
        userSources,
        logger: ctx.logger,
    })
}

const accountsStep: SetupStepDefinition = {
    id: CORE_SETUP_STEP_IDS.ACCOUNTS,
    audience: 'member',
    label: 'Connections',
    title: 'Connect your accounts',
    description:
        'Omni can also search your own email and files. Only you see what it finds in them.',
    order: 10,
    optional: true,
    status: async (ctx) => {
        const userSources = await personalSyncSources(ctx.user.id)
        if (userSources.length > 0) return { applies: true, done: true }
        const { availableToConnect } = await personalOffers(ctx, userSources)
        return { applies: availableToConnect.length > 0, done: false }
    },
    load: async (ctx): Promise<AccountsStepData> => {
        const userSources = await personalSyncSources(ctx.user.id)
        const [{ availableToConnect }, catalog, latestRuns, deployment] = await Promise.all([
            personalOffers(ctx, userSources),
            loadConnectorCatalog(),
            sourcesRepository.getLatestSyncRunsForSourceIds(userSources.map((source) => source.id)),
            fetchConnectorDeployment(),
        ])
        return {
            connected: userSources.map((source) => ({
                sourceId: source.id,
                name: source.name,
                connectorId:
                    catalog.connectors.find((connector) =>
                        connector.sourceTypes.includes(source.sourceType),
                    )?.id ?? null,
                sync: syncOf(latestRuns.get(source.id)),
                needsDriveFolders: waitsForDriveFolders(source),
            })),
            available: availableToConnect,
            deployment,
            isAdmin: ctx.user.role === 'admin',
        }
    },
}

export const coreSetupSteps: SetupStepDefinition[] = [
    modelsStep,
    appsStep,
    inviteStep,
    accountsStep,
]
