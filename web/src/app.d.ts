// for information about these interfaces
declare global {
    interface LocalFolderRoot {
        root_id: string
        label: string
        read_only: boolean
    }

    interface OmniDesktopNotifications {
        show(notification: { chatId: string; title: string; body: string }): void
    }

    interface Window {
        /** Present only inside the Omni desktop app. */
        omniDesktop?: {
            /** Opens an https link on this workspace in the system browser. */
            openExternal(url: string): void | Promise<void>
            notifications?: OmniDesktopNotifications
            /** Signs the app out of this workspace and revokes its device. */
            signOut?(): void
            /** Draws the app's window frame and its own pages in this theme. */
            setTheme?(preference: import('$lib/preferences/user-preferences').ThemePreference): void
            /** The device this app signed in as. Present together with `files`. */
            deviceId?: string
            /** Folders on this computer that the app shares with the workspace. */
            files?: {
                listFolders(): Promise<LocalFolderRoot[]>
                /** Opens the folder picker. Resolves to null when the user cancels. */
                pickFolder(): Promise<LocalFolderRoot | null>
                /** Opens the app's Local folders window. Missing in app versions before it. */
                openSettings?(): void
            }
        }
    }

    namespace App {
        interface Locals {
            user:
                | (NonNullable<import('$lib/server/auth').SessionValidationResult['user']> & {
                      /** Set when the request is authenticated by an API key. */
                      apiKeyId?: string
                  })
                | null
            session: import('$lib/server/auth').SessionValidationResult['session']
            apiKeyAllowedSources: string[] | null
            apiKeyScope: 'public' | 'user' | 'admin' | null
            /** Set only when the request was authenticated with a desktop device token. */
            desktopDeviceId: string | null
            requestId: string
            logger: import('$lib/server/logger').Logger
        }
        interface PageData {
            sidebarWidth: number
        }
    }
}

export {}
