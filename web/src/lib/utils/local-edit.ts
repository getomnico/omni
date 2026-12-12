export const LOCAL_EDIT_TOOLS = ['local_edit_file', 'local_write_file'] as const

export function isLocalEditTool(toolName: string): boolean {
    return (LOCAL_EDIT_TOOLS as readonly string[]).includes(toolName)
}

export type DiffLine = { kind: 'removed' | 'added'; text: string }

export type LocalEditPreview = {
    path: string
    lines: DiffLine[]
    /** A write replaces or creates the whole file, so there is nothing to compare against. */
    isWrite: boolean
}

function lines(text: string, kind: DiffLine['kind']): DiffLine[] {
    if (text === '') return []
    return text.split('\n').map((line) => ({ kind, text: line }))
}

function stringField(input: Record<string, unknown>, key: string): string | null {
    const value = input[key]
    return typeof value === 'string' ? value : null
}

/** What an edit or write would change, or null when the input isn't shaped like one. */
export function localEditPreview(
    toolName: string,
    input: Record<string, unknown>,
): LocalEditPreview | null {
    const path = stringField(input, 'path')
    if (path === null) return null

    if (toolName === 'local_edit_file') {
        const oldText = stringField(input, 'old_text')
        const newText = stringField(input, 'new_text')
        if (oldText === null || newText === null) return null
        return {
            path,
            isWrite: false,
            lines: [...lines(oldText, 'removed'), ...lines(newText, 'added')],
        }
    }
    if (toolName === 'local_write_file') {
        const content = stringField(input, 'content')
        if (content === null) return null
        return { path, isWrite: true, lines: lines(content, 'added') }
    }
    return null
}
