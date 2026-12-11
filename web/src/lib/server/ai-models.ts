import { z } from 'zod'
import { env } from '$env/dynamic/private'
import { logger } from '$lib/server/logger'

const aiModelSchema = z.object({
    id: z.string(),
    supportsVision: z.boolean(),
    routingTier: z.enum(['fast', 'balanced', 'frontier']).nullable(),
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

/** Auto needs rated models in at least two tiers, or there is nothing to choose between. */
export function isAutoAvailable(aiModels: Map<string, AIModel>): boolean {
    const tiers = new Set(
        [...aiModels.values()].map((m) => m.routingTier).filter((t) => t !== null),
    )
    return tiers.size >= 2
}
