import type { OmniServerExtension } from './types'

const modules = import.meta.glob<{ default: OmniServerExtension }>('/src/extensions/*/server.ts', {
    eager: true,
})

export const serverExtensions: OmniServerExtension[] = Object.entries(modules)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([, mod]) => mod.default)
