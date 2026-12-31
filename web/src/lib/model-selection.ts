export const MODEL_TIERS = ['fast', 'balanced', 'frontier'] as const
export type ModelTier = (typeof MODEL_TIERS)[number]

export const MODEL_TIER_LABELS: Record<ModelTier, string> = {
    fast: 'Fast',
    balanced: 'Balanced',
    frontier: 'Frontier',
}

/** Stands in for a model id when the user lets Omni pick the model. */
export const AUTO_MODEL_ID = 'auto'

/** The model fields of a `POST /api/chat` body. */
export function newChatModelFields(
    selectedModelId: string | null,
): { modelSelection: 'auto' } | { modelId: string | null } {
    return selectedModelId === AUTO_MODEL_ID
        ? { modelSelection: 'auto' }
        : { modelId: selectedModelId }
}

/** Whether a chat can take images; null when the AI service couldn't say. */
export type ImageSupport = boolean | null

export interface PickerModel {
    id: string
    displayName: string
    supportsVision?: boolean | null
    routing?: { routingTier: string | null } | null
}

/**
 * Image support for the model picked in a composer. Auto routes a chat that
 * starts with an image to a rated model that reads images, so Auto supports
 * images when any rated model does.
 */
export function imageSupportFor(
    models: PickerModel[],
    selectedModelId: string | null,
): ImageSupport {
    if (selectedModelId === AUTO_MODEL_ID) {
        const rated = models.filter((m) => m.routing?.routingTier)
        if (rated.some((m) => m.supportsVision === true)) return true
        if (rated.length > 0 && rated.every((m) => m.supportsVision === false)) return false
        return null
    }
    const model = models.find((m) => m.id === selectedModelId)
    return model?.supportsVision ?? null
}
