/**
 * Signs out of Omni. Inside the desktop app this signs the app out instead, which also revokes
 * its device: ending only the web session would let the app open a new one right away.
 */
export async function signOut(): Promise<void> {
    if (window.omniDesktop?.signOut) {
        window.omniDesktop.signOut()
        return
    }
    await fetch('/logout', { method: 'POST' })
    window.location.href = '/login'
}
