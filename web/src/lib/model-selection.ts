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
