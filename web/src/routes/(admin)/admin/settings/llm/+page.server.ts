import { serviceFetch } from '$lib/server/service-secret'
import { fail } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import {
    listActiveProviders,
    getProvider,
    getModel,
    createProvider,
    updateProvider,
    withDraftProvider,
    deleteProvider,
    listModelsByProvider,
    createModel,
    deleteModel,
    setDefaultModel,
    setSecondaryModel,
    setModelRole,
    setModelTier,
    createModelSeeds,
    MODEL_PROVIDER_TYPES,
    type ModelProviderConfig,
    type ModelProviderType,
    type ModelRole,
} from '$lib/server/db/model-providers'
import type { ModelProvider } from '$lib/server/db/schema'
import { fetchAIModels, isModelRated, modelRouting } from '$lib/server/ai-models'
import { MODEL_TIERS } from '$lib/model-selection'
import { z } from 'zod'
import { env } from '$env/dynamic/private'
import { logger } from '$lib/server/logger'
import {
    emitModelEvent,
    emitModelUpdated,
    emitProviderEvent,
    emitProviderUpdated,
} from '$lib/server/extensions/admin-events'
import type {
    AvailableModel,
    ListProviderModelsResponse,
    TestModelResponse,
} from '$lib/types/model-provider'

const VISION_MODES = ['auto', 'on', 'off']

async function reloadAIProviders() {
    try {
        await serviceFetch(`${env.AI_SERVICE_URL}/admin/reload-providers`, { method: 'POST' })
    } catch (err) {
        console.error('Failed to reload AI providers:', err)
    }
}

const MANAGED_PROVIDER_ERROR = "This provider is set by your deployment and can't be changed here"

export interface TokenAllowanceUsage {
    allowance: number
    used: number
    resetsAt: string
}

/** This month's usage of each provider that has a monthly token allowance, keyed by provider id. */
async function fetchTokenAllowances(): Promise<Record<string, TokenAllowanceUsage>> {
    try {
        const resp = await serviceFetch(`${env.AI_SERVICE_URL}/admin/token-allowances`, {
            signal: AbortSignal.timeout(5000),
        })
        if (!resp.ok) throw new Error(`AI service returned ${resp.status}`)
        const rows = (await resp.json()) as ({ providerId: string } & TokenAllowanceUsage)[]
        return Object.fromEntries(
            rows.map(({ providerId, allowance, used, resetsAt }) => [
                providerId,
                { allowance, used, resetsAt },
            ]),
        )
    } catch (err) {
        logger.warn('Could not load token allowances', { err })
        return {}
    }
}

function stripSecrets(config: Record<string, unknown>): Record<string, unknown> {
    return Object.fromEntries(Object.entries(config).filter(([key]) => key !== 'apiKey'))
}

async function requestProviderTest(
    providerId: string,
    init?: RequestInit,
): Promise<TestModelResponse> {
    const resp = await serviceFetch(`${env.AI_SERVICE_URL}/admin/providers/${providerId}/test`, {
        method: 'POST',
        ...init,
    })
    if (!resp.ok) throw new Error(`AI service returned ${resp.status}`)
    return (await resp.json()) as TestModelResponse
}

/** Tests a config before it's saved. */
async function testProviderConfig(
    providerType: ModelProviderType,
    config: ModelProviderConfig,
): Promise<{
    error: string
    detail?: string | null
    provider?: string | null
    statusCode?: number | null
    model?: string | null
} | null> {
    return withDraftProvider({ name: 'Connection test', providerType, config }, async (id) => {
        try {
            const body = await requestProviderTest(id)
            if (body.ok) return null
            return {
                error: body.error || 'Connection failed',
                detail: body.detail,
                provider: body.provider,
                statusCode: body.status_code,
                model: body.model,
            }
        } catch (err) {
            logger.error('Model test connection failed', err)
            return { error: 'Could not test provider connection' }
        }
    })
}

interface ConnectionFailure {
    message: string
    detail: string | null
}

/** The failure for each saved provider that can't list its models, keyed by provider id. */
async function checkProviderConnections(
    providers: ModelProvider[],
): Promise<Record<string, ConnectionFailure>> {
    const failures = await Promise.all(
        providers.map(async (provider): Promise<[string, ConnectionFailure] | null> => {
            try {
                const body = await requestProviderTest(provider.id, {
                    signal: AbortSignal.timeout(20000),
                })
                if (body.ok) return null
                return [
                    provider.id,
                    { message: body.error || 'Connection failed', detail: body.detail },
                ]
            } catch (err) {
                // An AI service outage says nothing about the provider itself.
                logger.warn('Could not check provider connection', { providerId: provider.id, err })
                return null
            }
        }),
    )
    return Object.fromEntries(failures.filter((failure) => failure !== null))
}

async function fetchProviderModels(
    providerId: string,
    opts: { catalog?: boolean } = {},
): Promise<AvailableModel[]> {
    // 'catalog' hits the unbounded-catalog endpoint used by the admin model
    // picker; the default endpoint returns the ranked shortlist.
    const path = `admin/providers/${providerId}/models${opts.catalog ? '/catalog' : ''}`
    try {
        const resp = await serviceFetch(`${env.AI_SERVICE_URL}/${path}`, { method: 'POST' })
        if (!resp.ok) return []

        const body = (await resp.json()) as ListProviderModelsResponse
        return body.models ?? []
    } catch (err) {
        logger.warn('Failed to fetch provider models', {
            providerId,
            catalog: !!opts.catalog,
            err,
        })
        return []
    }
}

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)

    const [providers, aiModels, allowances] = await Promise.all([
        listActiveProviders(),
        fetchAIModels(),
        fetchTokenAllowances(),
    ])

    const providersWithModels = await Promise.all(
        providers.map(async (p) => {
            const providerModels = await listModelsByProvider(p.id)
            return {
                id: p.id,
                name: p.name,
                providerType: p.providerType,
                config: stripSecrets(p.config as Record<string, unknown>),
                hasApiKey: !!(p.config as Record<string, unknown>).apiKey,
                managed: p.managed,
                tokenAllowance: allowances[p.id] ?? null,
                models: providerModels.map((m) => ({
                    id: m.id,
                    modelId: m.modelId,
                    displayName: m.displayName,
                    isDefault: m.isDefault,
                    isSecondary: m.isSecondary,
                    routing: modelRouting(aiModels, m.id),
                })),
            }
        }),
    )

    return {
        providers: providersWithModels,
        // Not awaited, so the page renders before the providers have answered.
        connectionErrors: checkProviderConnections(providers),
    }
}

export const actions: Actions = {
    add: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const name = (formData.get('name') as string)?.trim()
        const providerType = formData.get('providerType') as ModelProviderType

        if (!name) return fail(400, { error: 'Name is required' })
        if (!providerType || !MODEL_PROVIDER_TYPES.includes(providerType))
            return fail(400, { error: 'Invalid provider type' })

        const config = parseConfig(formData)
        const validation = validateConfig(providerType, config)
        if (validation) return fail(400, { error: validation })

        try {
            const connectionError = await testProviderConfig(providerType, config)
            if (connectionError) return fail(400, connectionError)

            const provider = await createProvider({ name, providerType, config })
            await emitProviderEvent(event, 'model', 'added', provider)
            const starters = await fetchProviderModels(provider.id)
            await createModelSeeds(
                provider.id,
                starters.map((m) => ({ modelId: m.model_id, displayName: m.display_name })),
            )
            await reloadAIProviders()
            return {
                success: true,
                message:
                    starters.length > 0
                        ? 'Provider connected'
                        : "Provider connected, but we couldn't list its models. Add one manually.",
            }
        } catch (err) {
            console.error('Failed to add provider:', err)
            return fail(500, { error: 'Failed to add provider' })
        }
    },

    edit: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        if (!id) return fail(400, { error: 'Provider ID is required' })

        const existing = await getProvider(id)
        if (!existing) return fail(404, { error: 'Provider not found' })
        if (existing.managed) return fail(403, { error: MANAGED_PROVIDER_ERROR })

        const name = (formData.get('name') as string)?.trim()
        const providerType = existing.providerType as ModelProviderType

        const config = parseConfig(formData)

        // Preserve existing API key if not provided
        if (!config.apiKey) {
            const existingConfig = existing.config as Record<string, unknown>
            config.apiKey = (existingConfig.apiKey as string) || null
        }

        const validation = validateConfig(providerType, config, true)
        if (validation) return fail(400, { error: validation })

        try {
            const connectionError = await testProviderConfig(providerType, config)
            if (connectionError) return fail(400, connectionError)

            await updateProvider(id, { name, config })
            await emitProviderUpdated(event, 'model', existing, {
                ...existing,
                name: name || existing.name,
                config,
            })
            await reloadAIProviders()
            return { success: true, message: 'Provider updated' }
        } catch (err) {
            console.error('Failed to update provider:', err)
            return fail(500, { error: 'Failed to update provider' })
        }
    },

    delete: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        if (!id) return fail(400, { error: 'Provider ID is required' })
        const existing = await getProvider(id)
        if (existing?.managed) return fail(403, { error: MANAGED_PROVIDER_ERROR })

        try {
            const deleted = await deleteProvider(id)
            if (deleted && existing && !existing.isDeleted) {
                await emitProviderEvent(event, 'model', 'removed', existing)
            }
            await reloadAIProviders()
            return { success: true, message: 'Provider deleted' }
        } catch (err) {
            console.error('Failed to delete provider:', err)
            return fail(500, { error: 'Failed to delete provider' })
        }
    },

    addModel: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const providerId = formData.get('providerId') as string
        const modelId = (formData.get('modelId') as string)?.trim()
        const displayName = (formData.get('displayName') as string)?.trim()
        const requestedRole = formData.get('role')
        const role: ModelRole =
            requestedRole === 'default' ||
            requestedRole === 'secondary' ||
            requestedRole === 'unassigned'
                ? requestedRole
                : formData.get('isDefault') === 'true'
                  ? 'default'
                  : formData.get('isSecondary') === 'true'
                    ? 'secondary'
                    : 'unassigned'

        if (!providerId) return fail(400, { error: 'Provider ID is required' })
        if (!modelId) return fail(400, { error: 'Model ID is required' })
        if (!displayName) return fail(400, { error: 'Display name is required' })
        const tier = z.enum(MODEL_TIERS).nullable().safeParse(formData.get('tier'))
        if (!tier.success) return fail(400, { error: 'Invalid model tier' })
        // A managed provider's models come from the deployment, and its
        // allowance counts tokens, not cost.
        if ((await getProvider(providerId))?.managed)
            return fail(403, { error: MANAGED_PROVIDER_ERROR })

        try {
            const created = await createModel({
                modelProviderId: providerId,
                modelId,
                displayName,
                isDefault: role === 'default',
                isSecondary: role === 'secondary',
                tier: tier.data,
            })
            await emitModelEvent(event, 'added', created)
            await reloadAIProviders()
            return { success: true, message: 'Model added' }
        } catch (err) {
            console.error('Failed to add model:', err)
            return fail(500, { error: 'Failed to add model' })
        }
    },

    deleteModel: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        if (!id) return fail(400, { error: 'Model ID is required' })
        const model = await getModel(id)
        if (model && (await getProvider(model.modelProviderId))?.managed)
            return fail(403, { error: MANAGED_PROVIDER_ERROR })

        try {
            const deleted = await deleteModel(id)
            if (deleted && model && !model.isDeleted) await emitModelEvent(event, 'removed', model)
            await reloadAIProviders()
            return { success: true, message: 'Model deleted' }
        } catch (err) {
            console.error('Failed to delete model:', err)
            return fail(500, { error: 'Failed to delete model' })
        }
    },

    setDefaultModel: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        if (!id) return fail(400, { error: 'Model ID is required' })

        try {
            const before = await getModel(id)
            await setDefaultModel(id)
            if (before) await emitModelUpdated(event, before)
            return { success: true, message: 'Default model updated' }
        } catch (err) {
            console.error('Failed to set default model:', err)
            return fail(500, { error: 'Failed to set default model' })
        }
    },

    checkModelRating: async ({ request, locals }) => {
        requireAdmin(locals)

        const formData = await request.formData()
        const modelId = (formData.get('modelId') as string)?.trim()
        const displayName = (formData.get('displayName') as string)?.trim()
        if (!modelId) return fail(400, { error: 'Model ID is required' })

        try {
            return { rated: await isModelRated(modelId, displayName || modelId) }
        } catch (err) {
            logger.warn('Failed to check model rating', { err })
            return fail(502, { error: 'Could not check the model tier' })
        }
    },

    discoverModels: async ({ request, locals }) => {
        requireAdmin(locals)

        const formData = await request.formData()
        const providerId = formData.get('providerId') as string
        if (!providerId) return fail(400, { error: 'Provider ID is required' })

        try {
            const provider = await getProvider(providerId)
            if (!provider) return fail(404, { error: 'Provider not found' })

            const models = await fetchProviderModels(provider.id, { catalog: true })
            return {
                models: models.map((m) => ({
                    modelId: m.model_id,
                    displayName: m.display_name,
                })),
            }
        } catch (err) {
            logger.error('Failed to discover provider models', { err })
            return { models: [] }
        }
    },

    setSecondaryModel: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        if (!id) return fail(400, { error: 'Model ID is required' })

        try {
            const before = await getModel(id)
            await setSecondaryModel(id)
            if (before) await emitModelUpdated(event, before)
            return { success: true, message: 'Secondary model updated' }
        } catch (err) {
            console.error('Failed to set secondary model:', err)
            return fail(500, { error: 'Failed to set secondary model' })
        }
    },

    setModelRole: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        const role = formData.get('role')
        if (!id) return fail(400, { error: 'Model ID is required' })
        if (role !== 'default' && role !== 'secondary' && role !== 'unassigned')
            return fail(400, { error: 'Invalid model role' })

        try {
            const before = await getModel(id)
            const updated = await setModelRole(id, role)
            if (!updated) return fail(404, { error: 'Model not found' })
            if (before) await emitModelUpdated(event, before)
            await reloadAIProviders()
            return { success: true, message: 'Model role updated' }
        } catch (err) {
            console.error('Failed to set model role:', err)
            return fail(500, { error: 'Failed to set model role' })
        }
    },

    setModelTier: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const id = formData.get('id') as string
        if (!id) return fail(400, { error: 'Model ID is required' })
        const tier = z.enum(MODEL_TIERS).safeParse(formData.get('tier'))
        if (!tier.success) return fail(400, { error: 'Invalid model tier' })

        try {
            const before = await getModel(id)
            const updated = await setModelTier(id, tier.data)
            if (!updated) return fail(404, { error: 'Model not found' })
            if (before) await emitModelUpdated(event, before)
            await reloadAIProviders()
            return { success: true, message: 'Tier set' }
        } catch (err) {
            console.error('Failed to set model tier:', err)
            return fail(500, { error: 'Failed to set model tier' })
        }
    },
}

function parseConfig(formData: FormData): ModelProviderConfig {
    return {
        apiKey: (formData.get('apiKey') as string) || null,
        apiUrl: (formData.get('apiUrl') as string) || null,
        regionName: (formData.get('regionName') as string) || null,
        projectId: (formData.get('projectId') as string) || null,
        visionMode: (formData.get('visionMode') as string) || 'auto',
    }
}

function validateConfig(
    providerType: string,
    config: ModelProviderConfig,
    isEdit = false,
): string | null {
    if (providerType === 'azure_foundry' && !config.apiUrl)
        return 'Endpoint URL is required for Azure AI Foundry'
    if (providerType === 'openai_compatible' && !config.apiUrl)
        return 'Base URL is required for OpenAI-compatible provider'
    if (providerType === 'anthropic' && !config.apiKey && !isEdit)
        return 'API key is required for Anthropic'
    if (providerType === 'openai' && !config.apiKey && !isEdit)
        return 'API key is required for OpenAI'
    if (providerType === 'gemini' && !config.apiKey && !isEdit)
        return 'API key is required for Gemini'
    if (providerType === 'vertex_ai' && !config.regionName)
        return 'GCP Region is required for Vertex AI'
    if (providerType === 'vertex_ai' && !config.projectId)
        return 'GCP Project ID is required for Vertex AI'
    if (config.visionMode && !VISION_MODES.includes(config.visionMode)) return 'Invalid vision mode'

    return null
}
