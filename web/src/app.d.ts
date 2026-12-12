// for information about these interfaces
declare global {
    interface Window {
        /** Present only inside the Omni desktop app. */
        omniDesktop?: {
            /** Opens an https link on this workspace in the system browser. */
            openExternal(url: string): void | Promise<void>
        }
    }

    namespace App {
        interface Locals {
            user: import('$lib/server/auth').SessionValidationResult['user']
            session: import('$lib/server/auth').SessionValidationResult['session']
            apiKeyAllowedSources: string[] | null
            apiKeyScope: 'public' | 'user' | 'admin' | null
            /** Set only when the request was authenticated with a desktop device token. */
            desktopDeviceId: string | null
            requestId: string
            logger: import('$lib/server/logger').Logger
        }
    }
}

export {}
