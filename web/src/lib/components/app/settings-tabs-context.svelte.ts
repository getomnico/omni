import { getContext, setContext } from 'svelte'
import type { SettingsTab } from './settings-tabs.svelte'

const KEY = Symbol('settings-tabs')

/**
 * Lets the settings shell hand a section's tabs to the page's PageHeader, which renders them
 * under the title. Pages without a PageHeader leave `claimed` false, and the shell renders the
 * tabs above the page instead.
 */
export class SettingsTabsState {
    tabs = $state<SettingsTab[]>([])
    claimed = $state(false)
}

export function provideSettingsTabs(): SettingsTabsState {
    const state = new SettingsTabsState()
    setContext(KEY, state)
    return state
}

export function useSettingsTabs(): SettingsTabsState | undefined {
    return getContext<SettingsTabsState | undefined>(KEY)
}
