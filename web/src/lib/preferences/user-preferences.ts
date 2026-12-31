import type { InputMode } from '$lib/components/user-input.svelte'
import type { ApprovalMode } from '$lib/types/approvals'

export type ThemePreference = 'light' | 'dark' | 'system'

export interface UserPreferences {
    inputMode: InputMode
    preferredModelId: string | null
    approvalMode: ApprovalMode
    theme: ThemePreference
    themeColorScheme: 'light' | 'dark'
}

export const DEFAULT_PREFERENCES: UserPreferences = {
    inputMode: 'chat',
    preferredModelId: null,
    approvalMode: 'ask',
    theme: 'light',
    themeColorScheme: 'light',
}

export const STORAGE_KEY = 'omni-user-preferences'
