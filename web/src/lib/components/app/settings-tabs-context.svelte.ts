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

    // The incoming page claims before the outgoing one is destroyed, so a single flag would be
    // cleared by the outgoing page's release.
    private readonly claimants = new Set<symbol>()

    claim(): () => void {
        const token = Symbol('claim')
        this.claimants.add(token)
        this.claimed = true
        return () => {
            this.claimants.delete(token)
            this.claimed = this.claimants.size > 0
        }
    }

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
