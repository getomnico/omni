export type MemoryKind = 'core' | 'note'
export type MemoryScope = 'user' | 'project'
export type MemorySource = 'assistant' | 'user' | 'import'

export type Memory = {
    id: string
    scope: MemoryScope
    projectId: string | null
    kind: MemoryKind
    subject: string
    content: string
    source: MemorySource
    sourceChatId: string | null
    expiresAt: string | null
    createdAt: string
    updatedAt: string
}

export type MemoryRevision = {
    id: string
    subject: string
    content: string
    source: MemorySource
    sourceChatId: string | null
    writtenAt: string
    replacedAt: string
}

export const MEMORY_SUBJECT_MAX_CHARS = 120
export const MEMORY_CONTENT_MAX_CHARS: Record<MemoryKind, number> = { core: 500, note: 2000 }

/** The project filter value for entries that belong to no project. */
export const PERSONAL_MEMORY_FILTER = 'personal'
