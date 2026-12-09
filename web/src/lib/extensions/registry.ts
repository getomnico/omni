import type { OmniExtension } from './types'

const modules = import.meta.glob<{ default: OmniExtension }>('/src/extensions/*/index.ts', {
    eager: true,
})

export const extensions: OmniExtension[] = Object.entries(modules)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([, mod]) => mod.default)
