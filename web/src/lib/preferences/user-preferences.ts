import type { InputMode } from '$lib/components/user-input.svelte'

export type ThemePreference = 'light' | 'dark' | 'system'

export interface UserPreferences {
    inputMode: InputMode
    preferredModelId: string | null
    theme: ThemePreference
    themeColorScheme: 'light' | 'dark'
    /** Sidebar width in rem. */
    sidebarWidth: number
}

export const DEFAULT_PREFERENCES: UserPreferences = {
    inputMode: 'chat',
    preferredModelId: null,
    theme: 'light',
    themeColorScheme: 'light',
    sidebarWidth: 16,
}

export const STORAGE_KEY = 'omni-user-preferences'
