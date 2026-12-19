import type { Component } from 'svelte'
import type { SetupStepProps } from '$lib/setup/types'

export interface AdminNavItem {
    /** Unique within the nav. An item with a core item's id replaces it. */
    id: string
    href: string
    label: string
    icon: Component<any>
    /** The id of another item. This one then shows as a tab on that item's page, not in the menu. */
    parent?: string
    /** Name of this item's own tab when other items are tabs under it. Defaults to `label`. */
    tabLabel?: string
    /** Lower values come first. Items without an order go last. */
    order?: number
}

export type ChatFeedbackType = 'upvote' | 'downvote'

/** Props for the `chat.afterMessages` slot, rendered after the chat's message list. */
export interface ChatSlotProps {
    chatId: string
    /** Visible assistant responses on the active branch, in order. */
    assistantMessageIds: string[]
    lastAssistantMessageId: string | null
    /** True while a response streams, waits on a tool approval, or shows an error. */
    isBusy: boolean
    /** The value this extension's `chatPageLoad` returned, or undefined if it has none or failed. */
    extensionData: unknown
    /** Records a vote on a response. Resolves to false when the vote was not saved. */
    submitFeedback: (messageId: string, type: ChatFeedbackType) => Promise<boolean>
}

/** Props for the `sidebar.footer` slot, rendered above the user menu in the sidebar. */
export interface SidebarFooterSlotProps {
    isAdmin: boolean
    /** The value this extension's `layoutLoad` returned, or undefined if it has none or failed. */
    extensionData: unknown
}

/** Props each named slot passes to the components that fill it. */
export interface ExtensionSlotProps {
    'chat.afterMessages': ChatSlotProps
    'sidebar.footer': SidebarFooterSlotProps
}

export type ExtensionSlotName = keyof ExtensionSlotProps

/** Named places in the UI where an extension can render a component. */
export type OmniExtensionSlots = {
    [K in ExtensionSlotName]?: Component<ExtensionSlotProps[K]>
}

export interface OmniExtension {
    id: string
    adminNav?: AdminNavItem[]
    slots?: OmniExtensionSlots
    /** Components for the setup steps this extension's server part defines, by step id. */
    setupSteps?: Record<string, Component<SetupStepProps>>
}
