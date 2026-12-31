/**
 * Desktop notifications for finished agent runs, in the browser and in the desktop app.
 * The choice is per browser, so it lives in localStorage and is read fresh: another tab
 * may have changed it.
 */

import { toast } from 'svelte-sonner'
import type { ChatRunFinished } from '$lib/types/chat-activity'
import { runNotification, type RunNotification } from './run-notification'

const CHOICE_KEY = 'omni-run-notifications'
const OFFERED_KEY = 'omni-run-notifications-offered'
/** Dispatched by the desktop app when one of its notifications is clicked. */
const DESKTOP_CLICK_EVENT = 'omni-desktop:open-chat'
/** Long enough for every open tab to have received the same finished run. */
const CLAIM_MS = 5000
const FOCUS_CHECK_MS = 1000

export type NotificationAvailability = 'ready' | 'ask' | 'blocked' | 'unsupported'

function desktop(): OmniDesktopNotifications | undefined {
    return window.omniDesktop?.notifications
}

export function notificationAvailability(): NotificationAvailability {
    if (desktop()) return 'ready'
    if (!('Notification' in window)) return 'unsupported'
    if (Notification.permission === 'granted') return 'ready'
    return Notification.permission === 'denied' ? 'blocked' : 'ask'
}

export function notificationsEnabled(): boolean {
    if (notificationAvailability() !== 'ready') return false
    const choice = localStorage.getItem(CHOICE_KEY)
    // The desktop app notifies unless told not to; a browser only once the user turned it on.
    return desktop() ? choice !== 'off' : choice === 'on'
}

/** Must be called from a user action: browsers refuse the permission prompt otherwise. */
export async function setNotificationsEnabled(enabled: boolean): Promise<boolean> {
    if (enabled && notificationAvailability() === 'ask') {
        await Notification.requestPermission()
    }
    const allowed = enabled && notificationAvailability() === 'ready'
    localStorage.setItem(CHOICE_KEY, allowed ? 'on' : 'off')
    return allowed
}

/** Offers notifications once, when the user first sends a message. */
export function offerNotifications(): void {
    if (notificationAvailability() === 'unsupported' || desktop()) return
    if (notificationAvailability() === 'blocked') return
    if (localStorage.getItem(CHOICE_KEY) !== null || localStorage.getItem(OFFERED_KEY) !== null) {
        return
    }
    localStorage.setItem(OFFERED_KEY, 'yes')
    toast('Get a notification when Omni finishes?', {
        duration: 15000,
        action: {
            label: 'Turn on',
            onClick: () => void setNotificationsEnabled(true),
        },
    })
}

const viewingLock = (chatId: string) => `omni-viewing:${chatId}`

function isLookingAt(): boolean {
    return document.visibilityState === 'visible' && document.hasFocus()
}

/**
 * Holds a lock while this tab is in front with the chat open, so no other tab notifies about
 * a chat the user is reading. Returns the function that stops tracking.
 */
export function trackViewedChat(chatId: string): () => void {
    let release: (() => void) | null = null
    const update = () => {
        if (isLookingAt() && release === null && 'locks' in navigator) {
            const held = new Promise<void>((resolve) => (release = resolve))
            void navigator.locks.request(viewingLock(chatId), { mode: 'shared' }, () => held)
        } else if (!isLookingAt() && release !== null) {
            release()
            release = null
        }
    }
    update()
    // Switching away from the app while an iframe has focus fires no event on this window.
    const timer = setInterval(update, FOCUS_CHECK_MS)
    window.addEventListener('focus', update)
    window.addEventListener('blur', update)
    document.addEventListener('visibilitychange', update)
    return () => {
        clearInterval(timer)
        window.removeEventListener('focus', update)
        window.removeEventListener('blur', update)
        document.removeEventListener('visibilitychange', update)
        release?.()
        release = null
    }
}

async function isViewedSomewhere(chatId: string): Promise<boolean> {
    if (!('locks' in navigator)) return false
    const { held } = await navigator.locks.query()
    return held?.some((lock) => lock.name === viewingLock(chatId)) ?? false
}

async function show(
    notification: RunNotification,
    openChat: (chatId: string) => void,
): Promise<void> {
    const app = desktop()
    if (app) {
        app.show(notification)
        return
    }
    const options = { body: notification.body, icon: '/apple-touch-icon.png' }
    try {
        const shown = new Notification(notification.title, options)
        shown.onclick = () => {
            window.focus()
            openChat(notification.chatId)
            shown.close()
        }
    } catch (error) {
        // Android browsers only allow notifications through the service worker.
        const registration = await navigator.serviceWorker?.getRegistration()
        if (!registration) throw error
        await registration.showNotification(notification.title, {
            ...options,
            data: { url: `/chat/${notification.chatId}` },
        })
    }
}

/** Shows one notification for a finished run, however many tabs are open. */
export async function notifyRunFinished(
    run: ChatRunFinished,
    openChat: (chatId: string) => void,
): Promise<void> {
    const notification = runNotification(run)
    if (!notification || !notificationsEnabled()) return
    if (await isViewedSomewhere(run.chatId)) return
    if (!('locks' in navigator)) return show(notification, openChat)
    await navigator.locks.request(
        `omni-notify:${run.chatId}`,
        { ifAvailable: true },
        async (lock) => {
            if (!lock) return
            await show(notification, openChat)
            await new Promise((resolve) => setTimeout(resolve, CLAIM_MS))
        },
    )
}

/** Opens the chat when a desktop app notification is clicked. Returns the unsubscribe function. */
export function onDesktopNotificationClick(openChat: (chatId: string) => void): () => void {
    const listener = (event: Event) => {
        const detail: unknown = event instanceof CustomEvent ? event.detail : null
        if (
            typeof detail === 'object' &&
            detail !== null &&
            'chatId' in detail &&
            typeof detail.chatId === 'string'
        ) {
            openChat(detail.chatId)
        }
    }
    window.addEventListener(DESKTOP_CLICK_EVENT, listener)
    return () => window.removeEventListener(DESKTOP_CLICK_EVENT, listener)
}
