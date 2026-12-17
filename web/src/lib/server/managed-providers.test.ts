import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { eq } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { ulid } from 'ulid'

process.env.ENCRYPTION_KEY ||= 'test-encryption-key-at-least-32-characters-long'
process.env.ENCRYPTION_SALT ||= 'test-salt-at-least-16-chars'

import * as schema from './db/schema'
import { decryptConfig } from './crypto/encryption'
import { startTestDb, stopTestDb } from './db/test-setup'
import {
    managedEmbeddingProviderFromEnv,
    managedLLMProviderFromEnv,
    parseModelList,
    syncManagedProviders,
} from './managed-providers'

let db: PostgresJsDatabase<typeof schema>

beforeAll(async () => {
    db = await startTestDb()
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    await db.delete(schema.models)
    await db.delete(schema.modelProviders)
    await db.delete(schema.embeddingProviders)
})

const ENV = {
    MANAGED_LLM_API_URL: 'https://llm.example.com/v1',
    MANAGED_LLM_API_KEY: 'key-1',
    MANAGED_LLM_MODELS: 'vendor/fast-model|Fast model, vendor/second-model',
    MANAGED_LLM_MONTHLY_TOKEN_ALLOWANCE: '10000000',
    MANAGED_EMBEDDING_API_URL: 'https://llm.example.com/v1',
    MANAGED_EMBEDDING_API_KEY: 'key-1',
    MANAGED_EMBEDDING_MODEL: 'vendor/embedder',
    MANAGED_EMBEDDING_DIMENSIONS: '1024',
}

async function managedLLM() {
    const [row] = await db
        .select()
        .from(schema.modelProviders)
        .where(eq(schema.modelProviders.managed, true))
    return row
}

async function managedEmbedding() {
    const [row] = await db
        .select()
        .from(schema.embeddingProviders)
        .where(eq(schema.embeddingProviders.managed, true))
    return row
}

describe('reading the environment', () => {
    it('defines nothing without a model list', () => {
        expect(managedLLMProviderFromEnv({})).toBeNull()
        expect(managedEmbeddingProviderFromEnv({})).toBeNull()
    })

    it('parses models with optional display names', () => {
        expect(parseModelList(' a|Model A , b,,a ')).toEqual([
            { modelId: 'a', displayName: 'Model A' },
            { modelId: 'b', displayName: 'b' },
        ])
    })

    it('rejects a bad allowance and an openai_compatible provider with no URL', () => {
        expect(() =>
            managedLLMProviderFromEnv({ ...ENV, MANAGED_LLM_MONTHLY_TOKEN_ALLOWANCE: '10M' }),
        ).toThrow(/whole number/)
        expect(() => managedLLMProviderFromEnv({ ...ENV, MANAGED_LLM_API_URL: '' })).toThrow(
            /MANAGED_LLM_API_URL/,
        )
    })
})

describe('syncManagedProviders', () => {
    it('creates the providers with default and secondary models on an empty install', async () => {
        await syncManagedProviders(db, ENV)

        const provider = await managedLLM()
        expect(provider.monthlyTokenAllowance).toBe(10_000_000)
        expect(decryptConfig(provider.config)).toMatchObject({
            apiKey: 'key-1',
            apiUrl: 'https://llm.example.com/v1',
        })
        const rows = await db
            .select()
            .from(schema.models)
            .where(eq(schema.models.modelProviderId, provider.id))
        const byId = Object.fromEntries(rows.map((m) => [m.modelId, m]))
        expect(byId['vendor/fast-model']).toMatchObject({
            displayName: 'Fast model',
            isDefault: true,
            isSecondary: false,
        })
        expect(byId['vendor/second-model']).toMatchObject({ isDefault: false, isSecondary: true })

        const embedding = await managedEmbedding()
        expect(embedding.isCurrent).toBe(true)
        expect(decryptConfig(embedding.config)).toMatchObject({
            model: 'vendor/embedder',
            dimensions: 1024,
            maxModelLen: 8192,
        })
    })

    it('leaves existing default models and current embeddings alone', async () => {
        const providerId = ulid()
        await db.insert(schema.modelProviders).values({
            id: providerId,
            name: 'Admin provider',
            providerType: 'anthropic',
            config: {},
        })
        await db.insert(schema.models).values({
            id: ulid(),
            modelProviderId: providerId,
            modelId: 'admin-model',
            displayName: 'Admin model',
            isDefault: true,
        })
        await db.insert(schema.embeddingProviders).values({
            id: ulid(),
            name: 'Admin embeddings',
            providerType: 'openai',
            config: {},
            isCurrent: true,
        })

        await syncManagedProviders(db, ENV)

        const managed = await db
            .select()
            .from(schema.models)
            .where(eq(schema.models.modelProviderId, (await managedLLM()).id))
        expect(managed.some((m) => m.isDefault)).toBe(false)
        expect(managed.find((m) => m.modelId === 'vendor/second-model')?.isSecondary).toBe(true)
        expect((await managedEmbedding()).isCurrent).toBe(false)
    })

    it('follows key and allowance changes, adds new models and is safe to run twice', async () => {
        await syncManagedProviders(db, ENV)
        await syncManagedProviders(db, ENV)
        const first = await managedLLM()

        await syncManagedProviders(db, {
            ...ENV,
            MANAGED_LLM_API_KEY: 'key-2',
            MANAGED_EMBEDDING_API_KEY: 'key-2',
            MANAGED_LLM_MONTHLY_TOKEN_ALLOWANCE: '500',
            MANAGED_LLM_MODELS: `${ENV.MANAGED_LLM_MODELS}, vendor/third-model`,
        })

        const updated = await managedLLM()
        expect(updated.id).toBe(first.id)
        expect(updated.monthlyTokenAllowance).toBe(500)
        expect(decryptConfig(updated.config)).toMatchObject({ apiKey: 'key-2' })
        expect(decryptConfig((await managedEmbedding()).config)).toMatchObject({
            apiKey: 'key-2',
        })
        const rows = await db
            .select()
            .from(schema.models)
            .where(eq(schema.models.modelProviderId, first.id))
        expect(rows.map((m) => m.modelId).sort()).toEqual([
            'vendor/fast-model',
            'vendor/second-model',
            'vendor/third-model',
        ])
    })

    it('keeps exactly the listed models, and moves the default when its model goes', async () => {
        await syncManagedProviders(db, ENV)
        await syncManagedProviders(db, {
            ...ENV,
            MANAGED_LLM_API_URL: 'https://other.example.com/v1',
            MANAGED_LLM_MODELS: 'other/model-a|Model A, vendor/second-model',
            MANAGED_EMBEDDING_PROVIDER_TYPE: 'openai_compatible',
        })

        const provider = await managedLLM()
        expect(decryptConfig(provider.config)).toMatchObject({
            apiUrl: 'https://other.example.com/v1',
            visionMode: 'auto',
        })
        const rows = await db
            .select()
            .from(schema.models)
            .where(eq(schema.models.modelProviderId, provider.id))
        const live = rows.filter((m) => !m.isDeleted)
        expect(live.map((m) => m.modelId).sort()).toEqual(['other/model-a', 'vendor/second-model'])
        const old = rows.find((m) => m.modelId === 'vendor/fast-model')
        expect(old).toMatchObject({ isDeleted: true, isDefault: false })
        expect(live.find((m) => m.modelId === 'other/model-a')?.isDefault).toBe(true)
        expect(live.find((m) => m.modelId === 'vendor/second-model')?.isSecondary).toBe(true)
        expect((await managedEmbedding()).providerType).toBe('openai_compatible')
    })

    it('deletes the providers and clears their keys when the variables go, and restores them when they return', async () => {
        await syncManagedProviders(db, ENV)
        await syncManagedProviders(db, {})

        const removed = await managedLLM()
        expect(removed.isDeleted).toBe(true)
        expect(decryptConfig(removed.config)).not.toHaveProperty('apiKey')
        const removedEmbedding = await managedEmbedding()
        expect(removedEmbedding).toMatchObject({ isDeleted: true, isCurrent: false })
        expect(decryptConfig(removedEmbedding.config)).not.toHaveProperty('apiKey')

        await syncManagedProviders(db, ENV)

        const back = await managedLLM()
        expect(back.id).toBe(removed.id)
        expect(back.isDeleted).toBe(false)
        expect(decryptConfig(back.config)).toMatchObject({ apiKey: 'key-1', visionMode: 'auto' })
        const models = await db
            .select()
            .from(schema.models)
            .where(eq(schema.models.modelProviderId, back.id))
        expect(models.every((m) => !m.isDeleted)).toBe(true)
        expect(models.find((m) => m.modelId === 'vendor/fast-model')?.isDefault).toBe(true)
        const embeddingBack = await managedEmbedding()
        expect(embeddingBack).toMatchObject({ isDeleted: false, isCurrent: true })
        expect(decryptConfig(embeddingBack.config)).toMatchObject({
            apiKey: 'key-1',
            model: 'vendor/embedder',
        })
    })
})
