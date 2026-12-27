import type { Handle } from '@sveltejs/kit'
import type { OmniEventListeners } from './events'
import type { SetupStepDefinition } from '$lib/server/setup/types'

export interface ChatPageLoadContext {
    chatId: string
    userId: string
    /** Ids of every message in the chat, on all branches. */
    messageIds: string[]
}

export interface LayoutLoadContext {
    userId: string
    role: string
}

/** Sign-in providers an extension can mark as locked on the Authentication page. */
export type LockableSignInProvider = 'okta' | 'entra'

/** Why a feature can't be used here, and where an admin can change that. */
export interface FeatureLock {
    /** One short sentence, e.g. "Available on paid plans." */
    reason: string
    action: { label: string; href: string }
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
     * Listeners the caller waits for, after the action has committed, so what they write isn't
     * lost if the server stops right after answering. Keep them quick: see `emitEvent`.
     */
    onAwaited?: OmniEventListeners
    /**
     * Loads this extension's data for the chat page. The result reaches the
     * `chat.afterMessages` slot as `extensionData`. A throw or timeout is
     * logged and the extension gets undefined.
     */
    chatPageLoad?: (ctx: ChatPageLoadContext) => Promise<unknown>
    /**
     * Steps this extension adds to the full-screen setup. Each one needs a
     * component with the same id in `OmniExtension.setupSteps`.
     */
    setupSteps?: SetupStepDefinition[]
    /**
     * Loads this extension's data for every page of a signed-in user. The
     * result reaches the `sidebar.footer` slot as `extensionData`. Keep it
     * cheap: it runs on each full page load. A throw or timeout is logged
     * and the extension gets undefined.
     */
    layoutLoad?: (ctx: LayoutLoadContext) => Promise<unknown>
    /**
     * Sign-in providers that admins can see but not set up or turn on. The
     * Authentication page shows each one greyed out with its reason and action.
     */
    lockedSignInProviders?: () => Promise<Partial<Record<LockableSignInProvider, FeatureLock>>>
    /**
     * Whether this extension has turned off open sign-up. When true, the sign-in page doesn't link
     * to `/signup`. The extension blocks `/signup` itself, in `handle`.
     */
    signUpClosed?: () => boolean
}
