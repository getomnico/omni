// for information about these interfaces
declare global {
    interface OmniDesktopNotifications {
        show(notification: { chatId: string; title: string; body: string }): void
    }

    interface Window {
        /** Present only inside the Omni desktop app. */
        omniDesktop?: {
            notifications?: OmniDesktopNotifications
        }
    }

    namespace App {
        interface Locals {
            user: import('$lib/server/auth').SessionValidationResult['user']
            session: import('$lib/server/auth').SessionValidationResult['session']
            apiKeyAllowedSources: string[] | null
            apiKeyScope: 'public' | 'user' | 'admin' | null
            requestId: string
            logger: import('$lib/server/logger').Logger
        }
        interface PageData {
            sidebarWidth: number
        }
    }
}

export {}
