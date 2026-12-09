import type { Handle } from '@sveltejs/kit'
import type { OmniEventListeners } from './events'

export interface ChatPageLoadContext {
    chatId: string
    userId: string
    /** Ids of every message in the chat, on all branches. */
    messageIds: string[]
}

export interface OmniServerExtension {
    id: string
    /**
     * Runs on every request after core's own handles, so `event.locals.user` is
     * already set. It can answer the request itself or call `resolve(event)`.
     */
    handle?: Handle
    /** Listeners for core events. See `emitEvent` for when they run. */
    on?: OmniEventListeners
    /**
     * Loads this extension's data for the chat page. The result reaches the
     * `chat.afterMessages` slot as `extensionData`. A throw or timeout is
     * logged and the extension gets undefined.
     */
    chatPageLoad?: (ctx: ChatPageLoadContext) => Promise<unknown>
}
