import type { Handle } from '@sveltejs/kit'
import type { OmniEventListeners } from './events'

export interface OmniServerExtension {
    id: string
    /**
     * Runs on every request after core's own handles, so `event.locals.user` is
     * already set. It can answer the request itself or call `resolve(event)`.
     */
    handle?: Handle
    /** Listeners for core events. See `emitEvent` for when they run. */
    on?: OmniEventListeners
}
