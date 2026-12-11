import { z } from 'zod'
import { env } from '$env/dynamic/private'
import { logger } from '$lib/server/logger'
import { MODEL_TIERS } from '$lib/model-selection'

const aiModelSchema = z.object({
    id: z.string(),
    supportsVision: z.boolean(),
    routingTier: z.enum(MODEL_TIERS).nullable(),
    tierListVersion: z.number().int(),
})

export type AIModel = z.infer<typeof aiModelSchema>
export type ModelRouting = Pick<AIModel, 'routingTier' | 'tierListVersion'>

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
    const { routingTier, tierListVersion } = model
    return { routingTier, tierListVersion }
}

const modelRatingSchema = z.object({ routingTier: z.enum(MODEL_TIERS).nullable() })

/** Whether the shipped tier list rates a model that hasn't been added yet. */
export async function isModelRated(modelId: string, displayName: string): Promise<boolean> {
    const resp = await fetch(`${env.AI_SERVICE_URL}/admin/models/rating`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ modelId, displayName }),
        signal: AbortSignal.timeout(5000),
    })
    if (!resp.ok) throw new Error(`AI service returned ${resp.status}`)
    return modelRatingSchema.parse(await resp.json()).routingTier !== null
}

/** Auto needs rated models in at least two tiers, or there is nothing to choose between. */
export function isAutoAvailable(aiModels: Map<string, AIModel>): boolean {
    const tiers = new Set(
        [...aiModels.values()].map((m) => m.routingTier).filter((t) => t !== null),
    )
    return tiers.size >= 2
}
