const STORAGE_KEY = 'omni-last-app-page'

/** Remembers the app page the user was on, so leaving settings returns them there. */
export function rememberAppPage(url: URL): void {
    try {
        sessionStorage.setItem(STORAGE_KEY, `${url.pathname}${url.search}`)
    } catch {
        // Storage can be unavailable (private mode, quota); the back link then goes Home.
    }
}

export function lastAppPage(): string {
    try {
        return sessionStorage.getItem(STORAGE_KEY) ?? '/'
    } catch {
        return '/'
    }
}
