import type { Theme } from './types'

// Token values live in app.css, keyed off data-theme. The .dark class only
// drives Tailwind's dark: variant inside ui/ primitives and the logo swap.
export function applyTheme(theme: Theme): void {
    if (typeof document === 'undefined') return
    const root = document.documentElement

    root.setAttribute('data-theme', theme.id)

    if (theme.colorScheme === 'dark') {
        root.classList.add('dark')
    } else {
        root.classList.remove('dark')
    }
}
