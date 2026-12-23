/**
 * Keeps `--app-height` at the height of the visual viewport.
 *
 * `interactive-widget=resizes-content` (app.html) makes Chromium shrink the
 * layout, and with it `100dvh`, when the on-screen keyboard opens. Safari does
 * not support it and lays the keyboard over the page instead, so there the
 * composer would end up underneath it; following the visual viewport keeps it
 * above the keyboard in both.
 *
 * Only for shells sized with `h-app` that never scroll the document itself.
 */
export function trackVisualViewportHeight(): () => void {
    const viewport = window.visualViewport
    if (!viewport) return () => {}

    const root = document.documentElement
    const update = () => {
        // A pinch-zoomed viewport is smaller too, but the page must not shrink with it.
        if (Math.abs(viewport.scale - 1) > 0.01) return
        root.style.setProperty('--app-height', `${viewport.height}px`)
        // Safari pans the whole page to reveal a focused field even though the
        // page itself never scrolls; once the page fits again, undo that pan.
        if (window.scrollY !== 0) window.scrollTo(0, 0)
    }

    update()
    viewport.addEventListener('resize', update)
    return () => {
        viewport.removeEventListener('resize', update)
        root.style.removeProperty('--app-height')
    }
}
