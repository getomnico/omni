import { serviceFetch } from '$lib/server/service-secret'
import { fail, type ActionFailure } from '@sveltejs/kit'
import { env } from '$env/dynamic/private'
import { withDraftProvider } from '$lib/server/db/embedding-providers'
import { logger } from '$lib/server/logger'
import {
    providerCatalogSchema,
    testConnectionResponseSchema,
    validateConfigResponseSchema,
    type ConfiguredProvider,
    type ProviderConfigValues,
    type ProviderKind,
    type ProviderSpec,
} from '$lib/types/provider-catalog'

export type CatalogResult = { specs: ProviderSpec[]; error: null } | { specs: null; error: string }

export async function fetchProviderCatalog(kind: ProviderKind): Promise<CatalogResult> {
    try {
        const response = await serviceFetch(`${env.AI_SERVICE_URL}/provider-catalog/${kind}`)
        if (!response.ok) {
            return { specs: null, error: `AI service returned ${response.status}` }
        }
        const parsed = providerCatalogSchema.safeParse(await response.json())
        if (!parsed.success) {
            logger.error(`Invalid ${kind} provider catalog from AI service`, parsed.error)
            return { specs: null, error: 'AI service returned an invalid provider list' }
        }
        return { specs: parsed.data, error: null }
    } catch (err) {
        logger.error(`Failed to load ${kind} provider catalog`, err)
        return { specs: null, error: 'Could not reach the AI service' }
    }
}

async function validateWithAIService(
    kind: ProviderKind,
    providerType: string,
    config: ProviderConfigValues,
    existingConfig: ProviderConfigValues | null,
): Promise<{ config: ProviderConfigValues } | { error: string }> {
    let response: Response
    try {
        response = await serviceFetch(
            `${env.AI_SERVICE_URL}/provider-catalog/${kind}/${encodeURIComponent(providerType)}/validate`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ config, existing_config: existingConfig }),
            },
        )
    } catch (err) {
        logger.error(`Failed to validate ${kind} provider config`, err)
        return { error: 'Could not reach the AI service' }
    }
    if (response.status === 404) return { error: `Unknown provider type: ${providerType}` }
    if (!response.ok) return { error: `AI service returned ${response.status}` }

    const parsed = validateConfigResponseSchema.safeParse(await response.json())
    if (!parsed.success) return { error: 'AI service returned an invalid response' }
    if (!parsed.data.ok || !parsed.data.config) {
        return { error: parsed.data.error ?? 'Invalid provider configuration' }
    }
    return { config: parsed.data.config }
}

/** Tests an embedding config before it's saved. Returns what went wrong, if anything. */
export async function testEmbeddingConnection(
    providerType: string,
    config: ProviderConfigValues,
): Promise<string | null> {
    return withDraftProvider({ name: 'Connection test', providerType, config }, async (id) => {
        try {
            const response = await serviceFetch(
                `${env.AI_SERVICE_URL}/provider-catalog/embedding/saved/${id}/test`,
                { method: 'POST' },
            )
            if (!response.ok) return `AI service returned ${response.status}`
            const parsed = testConnectionResponseSchema.safeParse(await response.json())
            if (!parsed.success) return 'AI service returned an invalid response'
            return parsed.data.ok ? null : `Connection failed: ${parsed.data.error}`
        } catch (err) {
            logger.error('Failed to test embedding provider', err)
            return 'Could not reach the AI service'
        }
    })
}

const CONFIG_FIELD_PREFIX = 'config.'

function submittedConfig(formData: FormData): ProviderConfigValues {
    const config: ProviderConfigValues = {}
    for (const [name, value] of formData.entries()) {
        if (!name.startsWith(CONFIG_FIELD_PREFIX) || typeof value !== 'string') continue
        config[name.slice(CONFIG_FIELD_PREFIX.length)] = value.trim() || null
    }
    return config
}

interface StoredProvider {
    id: string
    name: string
    providerType: string
    config: unknown
    isCurrent: boolean
    /** Set by the deployment's environment; admins can't edit or delete it. */
    managed?: boolean
}

const MANAGED_PROVIDER_ERROR = "This provider is set by your deployment and can't be changed here"

/** The DB helpers for each provider table share this shape. */
export interface ProviderStore {
    listActiveProviders(): Promise<StoredProvider[]>
    getProvider(id: string): Promise<StoredProvider | null>
    createProvider(input: {
        name: string
        providerType: string
        config: ProviderConfigValues
    }): Promise<StoredProvider>
    updateProvider(id: string, input: { config: ProviderConfigValues }): Promise<unknown>
    deleteProvider(id: string): Promise<boolean>
    setCurrentProvider(id: string): Promise<unknown>
}

function asConfigValues(config: unknown): ProviderConfigValues {
    if (config === null || typeof config !== 'object') return {}
    return config as ProviderConfigValues
}

export function toConfiguredProviders(
    rows: StoredProvider[],
    specs: ProviderSpec[] | null,
): ConfiguredProvider[] {
    return rows.map((row) => {
        const spec = specs?.find((s) => s.provider_type === row.providerType) ?? null
        const config = asConfigValues(row.config)
        const secretKeys = new Set(
            spec ? spec.fields.filter((f) => f.type === 'secret').map((f) => f.key) : [],
        )
        // Without a spec we can't tell which keys are secret, so send nothing.
        const publicConfig: ProviderConfigValues = spec
            ? Object.fromEntries(
                  spec.fields
                      .filter((f) => !secretKeys.has(f.key))
                      .map((f) => [f.key, config[f.key] ?? null]),
              )
            : {}
        return {
            id: row.id,
            providerType: row.providerType,
            label: row.managed ? row.name : (spec?.label ?? row.name),
            isCurrent: row.isCurrent,
            managed: row.managed === true,
            publicConfig,
            storedSecrets: [...secretKeys].filter((key) => !!config[key]),
        }
    })
}

type ActionResult =
    | { success: true; message: string; providerId: string }
    | ActionFailure<{ error: string }>

type ConnectionTest = (providerType: string, config: ProviderConfigValues) => Promise<string | null>

export async function addProvider(
    kind: ProviderKind,
    store: ProviderStore,
    formData: FormData,
    testConnection?: ConnectionTest,
): Promise<ActionResult> {
    const providerType = formData.get('providerType')
    if (typeof providerType !== 'string' || !providerType) {
        return fail(400, { error: 'Provider type is required' })
    }
    const catalog = await fetchProviderCatalog(kind)
    if (catalog.error !== null) return fail(503, { error: catalog.error })
    const spec = catalog.specs.find((s) => s.provider_type === providerType)
    if (!spec) return fail(400, { error: `Unknown provider type: ${providerType}` })

    const validated = await validateWithAIService(
        kind,
        providerType,
        submittedConfig(formData),
        null,
    )
    if ('error' in validated) return fail(400, { error: validated.error })
    const connectionError = await testConnection?.(providerType, validated.config)
    if (connectionError) return fail(400, { error: connectionError })

    try {
        const provider = await store.createProvider({
            name: spec.label,
            providerType,
            config: validated.config,
        })
        return { success: true, message: `${spec.label} connected`, providerId: provider.id }
    } catch (err) {
        logger.error(`Failed to add ${kind} provider`, err)
        return fail(500, { error: 'Failed to save provider' })
    }
}

export async function editProvider(
    kind: ProviderKind,
    store: ProviderStore,
    formData: FormData,
    testConnection?: ConnectionTest,
): Promise<ActionResult> {
    const id = formData.get('id')
    if (typeof id !== 'string' || !id) return fail(400, { error: 'Provider ID is required' })
    const existing = await store.getProvider(id)
    if (!existing) return fail(404, { error: 'Provider not found' })
    if (existing.managed) return fail(403, { error: MANAGED_PROVIDER_ERROR })

    const validated = await validateWithAIService(
        kind,
        existing.providerType,
        submittedConfig(formData),
        asConfigValues(existing.config),
    )
    if ('error' in validated) return fail(400, { error: validated.error })
    const connectionError = await testConnection?.(existing.providerType, validated.config)
    if (connectionError) return fail(400, { error: connectionError })

    try {
        await store.updateProvider(id, { config: validated.config })
        return { success: true, message: `${existing.name} updated`, providerId: id }
    } catch (err) {
        logger.error(`Failed to update ${kind} provider`, err)
        return fail(500, { error: 'Failed to update provider' })
    }
}

export async function removeProvider(
    store: ProviderStore,
    formData: FormData,
): Promise<ActionResult> {
    const id = formData.get('id')
    if (typeof id !== 'string' || !id) return fail(400, { error: 'Provider ID is required' })
    const existing = await store.getProvider(id)
    if (existing?.managed) return fail(403, { error: MANAGED_PROVIDER_ERROR })
    await store.deleteProvider(id)
    return { success: true, message: 'Provider removed', providerId: id }
}

export async function makeProviderCurrent(
    store: ProviderStore,
    formData: FormData,
): Promise<ActionResult> {
    const id = formData.get('id')
    if (typeof id !== 'string' || !id) return fail(400, { error: 'Provider ID is required' })
    await store.setCurrentProvider(id)
    return { success: true, message: 'Current provider updated', providerId: id }
}
