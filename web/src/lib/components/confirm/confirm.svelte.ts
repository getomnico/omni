import { beforeNavigate, goto } from '$app/navigation'

// window.confirm returns false without asking in the macOS desktop app (WKWebView shows no
// JavaScript dialogs), so every question goes through this in-page dialog instead.

export interface ConfirmOptions {
    title: string
    message?: string
    confirmLabel?: string
    destructive?: boolean
}

interface PendingConfirm extends ConfirmOptions {
    resolve: (confirmed: boolean) => void
}

export const confirmState = $state<{ pending: PendingConfirm | null }>({ pending: null })

/** Asks in the page's own dialog. Resolves to true only if the user confirms. */
export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
    confirmState.pending?.resolve(false)
    return new Promise((resolve) => {
        confirmState.pending = { ...options, resolve }
    })
}

export function settleConfirm(confirmed: boolean): void {
    const pending = confirmState.pending
    confirmState.pending = null
    pending?.resolve(confirmed)
}

const UNSAVED_TITLE = 'Leave without saving?'
const UNSAVED_MESSAGE = 'You have unsaved changes. They will be lost if you leave this page.'

/**
 * Asks before an in-app navigation while shouldAsk() is true. Call it during component init.
 * Closing the tab or window is left to the page's own beforeunload handler.
 */
export function confirmBeforeLeaving(shouldAsk: () => boolean): void {
    let leaving = false
    beforeNavigate((navigation) => {
        if (leaving || navigation.type === 'leave' || !shouldAsk()) return
        const to = navigation.to?.url
        navigation.cancel()
        if (!to) return
        void confirmDialog({
            title: UNSAVED_TITLE,
            message: UNSAVED_MESSAGE,
            confirmLabel: 'Leave',
            destructive: true,
        }).then((confirmed) => {
            if (!confirmed) return
            leaving = true
            void goto(to).finally(() => {
                leaving = false
            })
        })
    })
}
