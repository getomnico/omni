export type MemoryMode = 'off' | 'on'

/** What a workspace that never chose gets. */
export const DEFAULT_WORKSPACE_MEMORY_MODE: MemoryMode = 'off'

/** Reads a stored mode. `chat` and `full` are earlier spellings of `on`. */
export function parseMemoryMode(value: unknown): MemoryMode | null {
    if (value === 'off') return 'off'
    if (value === 'on' || value === 'chat' || value === 'full') return 'on'
    return null
}
export type UserMemoryMode = MemoryMode
export type DoclingQualityPreset = 'fast' | 'balanced' | 'quality'

export interface GlobalConfiguration {
    doclingEnabled: boolean
    doclingQualityPreset: DoclingQualityPreset
    memoryModeDefault: MemoryMode
}

export interface UserConfiguration {
    memoryMode: MemoryMode | null
    timezone: string | null
}
