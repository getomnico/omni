import type { Component } from 'svelte'

export interface AdminNavItem {
    /** Unique within the nav. An item with a core item's id replaces it. */
    id: string
    href: string
    label: string
    icon: Component<any>
    /** Lower values come first. Items without an order go last. */
    order?: number
}

/** Named places in the UI where an extension can render a component. */
export interface OmniExtensionSlots {}

export interface OmniExtension {
    id: string
    adminNav?: AdminNavItem[]
    slots?: OmniExtensionSlots
}
