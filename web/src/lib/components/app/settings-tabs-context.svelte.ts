import { getContext, setContext } from 'svelte'
import type { SettingsTab } from './settings-tabs.svelte'

const KEY = Symbol('settings-tabs')

/**
 * Lets the settings shell hand a section's tabs to the page's PageHeader, which renders them
 * under the title. Pages without a PageHeader leave `claimed` false, and the shell renders the
 * tabs above the page instead.
 */
export class SettingsTabsState {
    constructor(private readonly source: () => SettingsTab[]) {}

    claimed = $state(false)

    get tabs(): SettingsTab[] {
        return this.source()
    }
}

export function provideSettingsTabs(source: () => SettingsTab[]): SettingsTabsState {
    const state = new SettingsTabsState(source)
    setContext(KEY, state)
    return state
}

export function useSettingsTabs(): SettingsTabsState | undefined {
    return getContext<SettingsTabsState | undefined>(KEY)
}
