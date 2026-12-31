/**
 * Model and embedding providers that the deployment defines in its
 * environment, so a new install can chat and search with no setup.
 *
 * The web service reads the MANAGED_LLM_* and MANAGED_EMBEDDING_* variables
 * at start and keeps one managed row per table in step with them:
 *
 * - The first time a provider is defined, it is created. Its first model
 *   becomes the default and its second the secondary, unless the install
 *   already has those. A new embedding provider becomes current if there is
 *   none.
 * - On later starts, its name, URL, API key and token allowance follow the
 *   environment, and its models are exactly the listed ones. A default or
 *   secondary role that no model holds goes to the first or second listed
 *   model; other roles are left to admins. The embedding model is fixed once
 *   created, because changing it means re-indexing.
 * - When the variables are removed, the provider is deleted and its key
 *   cleared, so nothing can use it. If they come back, it comes back.
 *
 * Admins can't edit or delete a managed provider, so its key can't be sent
 * elsewhere. They add their own providers and pick other defaults instead.
 */
import { and, eq, sql } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { ulid } from 'ulid'
import * as schema from './db/schema'
import { embeddingProviders, modelProviders, models } from './db/schema'
import { decryptConfig, encryptConfig } from './crypto/encryption'
import { MODEL_PROVIDER_TYPES, type ModelProviderType } from './db/model-providers'
import { logger } from './logger'

type Database = PostgresJsDatabase<typeof schema>
type Env = Record<string, string | undefined>

// Shared with nothing else; serializes replicas that start at the same time.
const MANAGED_PROVIDERS_LOCK_KEY = 5_142_877

const DEFAULT_LLM_PROVIDER_NAME = 'Included models'
const DEFAULT_EMBEDDING_PROVIDER_NAME = 'Included embeddings'
const DEFAULT_EMBEDDING_MAX_MODEL_LEN = 8192

export interface ManagedModel {
    modelId: string
    displayName: string
}

export interface ManagedLLMProvider {
    name: string
    providerType: ModelProviderType
    apiUrl: string | null
    apiKey: string | null
    models: ManagedModel[]
    monthlyTokenAllowance: number | null
}

export interface ManagedEmbeddingProvider {
    name: string
    providerType: string
    apiUrl: string | null
    apiKey: string | null
    model: string
    dimensions: number | null
    maxModelLen: number
}

function value(env: Env, key: string): string | null {
    const v = env[key]?.trim()
    return v ? v : null
}

function positiveInt(env: Env, key: string, allowZero = false): number | null {
    const raw = value(env, key)
    if (raw === null) return null
    if (!/^\d+$/.test(raw)) throw new Error(`${key} must be a whole number, got "${raw}"`)
    const n = Number(raw)
    if (!Number.isSafeInteger(n) || (n === 0 && !allowZero))
        throw new Error(`${key} is out of range: ${raw}`)
    return n
}

/** Parses "id|Display name, id2" into models; the display name defaults to the id. */
export function parseModelList(raw: string): ManagedModel[] {
    const seen = new Set<string>()
    const out: ManagedModel[] = []
    for (const item of raw.split(',')) {
        const [id, ...rest] = item.split('|')
        const modelId = id.trim()
        if (!modelId || seen.has(modelId)) continue
        seen.add(modelId)
        out.push({ modelId, displayName: rest.join('|').trim() || modelId })
    }
    return out
}

/** The managed LLM provider the environment defines, or null if it defines none. */
export function managedLLMProviderFromEnv(env: Env): ManagedLLMProvider | null {
    const modelList = value(env, 'MANAGED_LLM_MODELS')
    if (modelList === null) return null
    const parsedModels = parseModelList(modelList)
    if (parsedModels.length === 0) throw new Error('MANAGED_LLM_MODELS lists no models')

    const providerType = (value(env, 'MANAGED_LLM_PROVIDER_TYPE') ??
        'openai_compatible') as ModelProviderType
    if (!MODEL_PROVIDER_TYPES.includes(providerType))
        throw new Error(`MANAGED_LLM_PROVIDER_TYPE "${providerType}" is not a known type`)
    const apiUrl = value(env, 'MANAGED_LLM_API_URL')
    if (providerType === 'openai_compatible' && !apiUrl)
        throw new Error('MANAGED_LLM_API_URL is required for an openai_compatible provider')

    return {
        name: value(env, 'MANAGED_LLM_PROVIDER_NAME') ?? DEFAULT_LLM_PROVIDER_NAME,
        providerType,
        apiUrl,
        apiKey: value(env, 'MANAGED_LLM_API_KEY'),
        models: parsedModels,
        monthlyTokenAllowance: positiveInt(env, 'MANAGED_LLM_MONTHLY_TOKEN_ALLOWANCE', true),
    }
}

/** The managed embedding provider the environment defines, or null if it defines none. */
export function managedEmbeddingProviderFromEnv(env: Env): ManagedEmbeddingProvider | null {
    const model = value(env, 'MANAGED_EMBEDDING_MODEL')
    if (model === null) return null
    return {
        name: value(env, 'MANAGED_EMBEDDING_PROVIDER_NAME') ?? DEFAULT_EMBEDDING_PROVIDER_NAME,
        providerType: value(env, 'MANAGED_EMBEDDING_PROVIDER_TYPE') ?? 'openai',
        apiUrl: value(env, 'MANAGED_EMBEDDING_API_URL'),
        apiKey: value(env, 'MANAGED_EMBEDDING_API_KEY'),
        model,
        dimensions: positiveInt(env, 'MANAGED_EMBEDDING_DIMENSIONS'),
        maxModelLen:
            positiveInt(env, 'MANAGED_EMBEDDING_MAX_MODEL_LEN') ?? DEFAULT_EMBEDDING_MAX_MODEL_LEN,
    }
}

/** A stored config without its API key, kept when a provider is removed. */
function withoutKey(config: unknown): Record<string, unknown> {
    const rest = { ...decryptConfig(config) }
    delete rest.apiKey
    return rest
}

type Tx = Parameters<Parameters<Database['transaction']>[0]>[0]

async function hasRole(
    tx: Tx,
    column: typeof models.isDefault | typeof models.isSecondary,
): Promise<boolean> {
    const rows = await tx
        .select({ id: models.id })
        .from(models)
        .where(and(eq(column, true), eq(models.isDeleted, false)))
        .limit(1)
    return rows.length > 0
}

async function syncLLMProvider(tx: Tx, wanted: ManagedLLMProvider | null): Promise<void> {
    const [existing] = await tx
        .select()
        .from(modelProviders)
        .where(eq(modelProviders.managed, true))
        .limit(1)

    if (!wanted) {
        if (existing && !existing.isDeleted) {
            await tx
                .update(models)
                .set({
                    isDeleted: true,
                    isDefault: false,
                    isSecondary: false,
                    updatedAt: new Date(),
                })
                .where(eq(models.modelProviderId, existing.id))
            await tx
                .update(modelProviders)
                .set({
                    isDeleted: true,
                    config: encryptConfig(withoutKey(existing.config)),
                    updatedAt: new Date(),
                })
                .where(eq(modelProviders.id, existing.id))
            logger.info('Removed the managed model provider', { providerId: existing.id })
        }
        return
    }

    let providerId: string
    if (!existing) {
        providerId = ulid()
        await tx.insert(modelProviders).values({
            id: providerId,
            name: wanted.name,
            providerType: wanted.providerType,
            config: encryptConfig({
                apiKey: wanted.apiKey,
                apiUrl: wanted.apiUrl,
                visionMode: 'auto',
            }),
            managed: true,
            monthlyTokenAllowance: wanted.monthlyTokenAllowance,
        })
        logger.info('Created the managed model provider', { providerId })
    } else {
        providerId = existing.id
        const current = decryptConfig(existing.config) as Record<string, unknown>
        const changed =
            existing.isDeleted ||
            existing.name !== wanted.name ||
            existing.providerType !== wanted.providerType ||
            current.apiKey !== wanted.apiKey ||
            current.apiUrl !== wanted.apiUrl ||
            existing.monthlyTokenAllowance !== wanted.monthlyTokenAllowance
        if (changed) {
            await tx
                .update(modelProviders)
                .set({
                    isDeleted: false,
                    name: wanted.name,
                    providerType: wanted.providerType,
                    config: encryptConfig({
                        visionMode: 'auto',
                        ...current,
                        apiKey: wanted.apiKey,
                        apiUrl: wanted.apiUrl,
                    }),
                    monthlyTokenAllowance: wanted.monthlyTokenAllowance,
                    updatedAt: new Date(),
                })
                .where(eq(modelProviders.id, providerId))
            logger.info('Updated the managed model provider', { providerId })
        }
    }

    // The provider's models are exactly the listed ones: the deployment may
    // switch providers or models, and an old model id would fail on the new
    // endpoint. Listed models are added or brought back; others are removed.
    const rows = await tx
        .select({ id: models.id, modelId: models.modelId, isDeleted: models.isDeleted })
        .from(models)
        .where(eq(models.modelProviderId, providerId))
    const listed = new Set(wanted.models.map((m) => m.modelId))
    const stale = rows.filter((r) => !r.isDeleted && !listed.has(r.modelId))
    for (const row of stale) {
        await tx
            .update(models)
            .set({ isDeleted: true, isDefault: false, isSecondary: false, updatedAt: new Date() })
            .where(eq(models.id, row.id))
    }

    let needsDefault = !(await hasRole(tx, models.isDefault))
    let needsSecondary = !(await hasRole(tx, models.isSecondary))
    let changedModels = stale.length
    for (const [position, model] of wanted.models.entries()) {
        const row = rows.find((r) => r.modelId === model.modelId)
        const isDefault = needsDefault && position === 0
        const isSecondary = !isDefault && needsSecondary && position === 1
        if (isDefault) needsDefault = false
        if (isSecondary) needsSecondary = false
        if (!row) {
            await tx.insert(models).values({
                id: ulid(),
                modelProviderId: providerId,
                modelId: model.modelId,
                displayName: model.displayName,
                isDefault,
                isSecondary,
            })
            changedModels++
        } else if (row.isDeleted || isDefault || isSecondary) {
            await tx
                .update(models)
                .set({
                    isDeleted: false,
                    ...(isDefault ? { isDefault } : {}),
                    ...(isSecondary ? { isSecondary } : {}),
                    updatedAt: new Date(),
                })
                .where(eq(models.id, row.id))
            changedModels++
        }
    }
    if (changedModels > 0) {
        logger.info('Synced the managed models', { providerId, changed: changedModels })
    }
}

function embeddingConfig(wanted: ManagedEmbeddingProvider): Record<string, unknown> {
    const config: Record<string, unknown> = {
        model: wanted.model,
        maxModelLen: wanted.maxModelLen,
    }
    if (wanted.apiUrl) config.apiUrl = wanted.apiUrl
    if (wanted.apiKey) config.apiKey = wanted.apiKey
    if (wanted.dimensions) config.dimensions = wanted.dimensions
    return config
}

async function syncEmbeddingProvider(
    tx: Tx,
    wanted: ManagedEmbeddingProvider | null,
): Promise<void> {
    const [existing] = await tx
        .select()
        .from(embeddingProviders)
        .where(eq(embeddingProviders.managed, true))
        .limit(1)

    if (!wanted) {
        if (existing && !existing.isDeleted) {
            await tx
                .update(embeddingProviders)
                .set({
                    isDeleted: true,
                    isCurrent: false,
                    config: encryptConfig(withoutKey(existing.config)),
                    updatedAt: new Date(),
                })
                .where(eq(embeddingProviders.id, existing.id))
            logger.info('Removed the managed embedding provider', { providerId: existing.id })
        }
        return
    }

    const [current] = await tx
        .select({ id: embeddingProviders.id })
        .from(embeddingProviders)
        .where(and(eq(embeddingProviders.isCurrent, true), eq(embeddingProviders.isDeleted, false)))
        .limit(1)

    if (!existing) {
        const id = ulid()
        await tx.insert(embeddingProviders).values({
            id,
            name: wanted.name,
            providerType: wanted.providerType,
            config: encryptConfig(embeddingConfig(wanted)),
            isCurrent: !current,
            managed: true,
        })
        logger.info('Created the managed embedding provider', { providerId: id })
        return
    }

    // The model and dimensions stay as created: changing them means re-indexing.
    const stored = decryptConfig(existing.config) as Record<string, unknown>
    const next = { ...stored }
    delete next.apiUrl
    delete next.apiKey
    if (wanted.apiUrl) next.apiUrl = wanted.apiUrl
    if (wanted.apiKey) next.apiKey = wanted.apiKey
    if (stored.model !== wanted.model || (stored.dimensions ?? null) !== wanted.dimensions) {
        logger.warn(
            'The managed embedding model in the environment differs from the stored one; keeping the stored one',
            { providerId: existing.id },
        )
    }
    if (
        existing.isDeleted ||
        existing.name !== wanted.name ||
        existing.providerType !== wanted.providerType ||
        stored.apiUrl !== next.apiUrl ||
        stored.apiKey !== next.apiKey
    ) {
        await tx
            .update(embeddingProviders)
            .set({
                name: wanted.name,
                providerType: wanted.providerType,
                config: encryptConfig(next),
                // Back after its variables were removed: current again if nothing else is.
                ...(existing.isDeleted ? { isDeleted: false, isCurrent: !current } : {}),
                updatedAt: new Date(),
            })
            .where(eq(embeddingProviders.id, existing.id))
        logger.info('Updated the managed embedding provider', { providerId: existing.id })
    }
}

/** Brings the managed providers in line with the environment. */
export async function syncManagedProviders(database: Database, env: Env): Promise<void> {
    const llm = managedLLMProviderFromEnv(env)
    const embedding = managedEmbeddingProviderFromEnv(env)
    await database.transaction(async (tx) => {
        await tx.execute(sql`SELECT pg_advisory_xact_lock(${MANAGED_PROVIDERS_LOCK_KEY})`)
        await syncLLMProvider(tx, llm)
        await syncEmbeddingProvider(tx, embedding)
    })
}

/** Runs the sync in the background at start, retrying while the database comes up. */
export function startManagedProviderSync(database: Database, env: Env): void {
    try {
        managedLLMProviderFromEnv(env)
        managedEmbeddingProviderFromEnv(env)
    } catch (err) {
        logger.error('The managed provider settings are not valid; skipping the sync', err)
        return
    }
    const attempt = async (n: number): Promise<void> => {
        try {
            await syncManagedProviders(database, env)
        } catch (err) {
            if (n >= 5) {
                logger.error('Could not sync the managed providers', err)
                return
            }
            logger.warn('Managed provider sync failed; retrying', { attempt: n, err })
            setTimeout(() => void attempt(n + 1), 2000 * 2 ** n)
        }
    }
    void attempt(1)
}
