import { getContext, setContext } from 'svelte'
import type { FormValues } from './response'

export type WidgetHost = {
    /** Sends text as the user's next message. */
    sendMessage: (text: string) => Promise<boolean>
    /** The answers already submitted for a form, if any. */
    responseFor: (widgetId: string, formId: string) => FormValues | null
}

const KEY = Symbol('widget-host')

export function setWidgetHost(host: WidgetHost): void {
    setContext(KEY, host)
}

/** Null outside a chat, where widgets render read-only. */
export function getWidgetHost(): WidgetHost | null {
    return getContext<WidgetHost | undefined>(KEY) ?? null
}
