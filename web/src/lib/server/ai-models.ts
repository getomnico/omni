import { z } from 'zod'
import { env } from '$env/dynamic/private'
import { logger } from '$lib/server/logger'
import type { ModelProviderType, ModelSeed } from '$lib/server/db/model-providers'

const aiModelSchema = z.object({
    id: z.string(),
    supportsVision: z.boolean(),
    routingTier: z.enum(['low', 'medium', 'high']).nullable(),
    routingTierSource: z.enum(['list', 'override', 'unrated']),
    tierListVersion: z.number().int(),
})

const predefinedModelsSchema = z.record(
    z.string(),
    z.array(z.object({ model_id: z.string(), display_name: z.string() })),
)

export type AIModel = z.infer<typeof aiModelSchema>
export type ModelRouting = Pick<AIModel, 'routingTier' | 'routingTierSource' | 'tierListVersion'>

/** What the AI service knows about each active model, keyed by model row id. */
export async function fetchAIModels(): Promise<Map<string, AIModel>> {
    try {
        const resp = await fetch(`${env.AI_SERVICE_URL}/models`, {
            signal: AbortSignal.timeout(5000),
        })
        if (!resp.ok) throw new Error(`AI service returned ${resp.status}`)
        const models = z.array(aiModelSchema).parse(await resp.json())
        return new Map(models.map((m) => [m.id, m]))
    } catch (err) {
        // Pages that list models must still load while the AI service is down.
        logger.warn('Failed to fetch model details from the AI service', { err })
        return new Map()
    }
}

export function modelRouting(aiModels: Map<string, AIModel>, id: string): ModelRouting | null {
    const model = aiModels.get(id)
    if (!model) return null
    const { routingTier, routingTierSource, tierListVersion } = model
    return { routingTier, routingTierSource, tierListVersion }
}

export async function fetchPredefinedModels(providerType: ModelProviderType): Promise<ModelSeed[]> {
    const resp = await fetch(`${env.AI_SERVICE_URL}/models/predefined`)
    if (!resp.ok) throw new Error(`Could not load predefined models: ${resp.status}`)
    const predefined = predefinedModelsSchema.parse(await resp.json())
    const models = predefined[providerType]
    if (!models) throw new Error(`No predefined model list for provider type ${providerType}`)
    return models.map((m) => ({ modelId: m.model_id, displayName: m.display_name }))
}
