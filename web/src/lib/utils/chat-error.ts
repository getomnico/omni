const GENERATION_FAILED_PREFIX = 'Failed to generate response'
const MAX_DETAIL_LENGTH = 240

export type DisplayedChatError = {
    title: string
    detail: string | null
}

// Provider SDK errors arrive as "Error code: 401 - {'type': 'error', 'error': {'message': ...}}".
// The last "message" field is the part a person can act on.
const NESTED_MESSAGE = /["']message["']\s*:\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')/g

function extractNestedMessage(raw: string): string | null {
    let last: string | null = null
    for (const match of raw.matchAll(NESTED_MESSAGE)) {
        last = (match[1] ?? match[2]).replace(/\\(['"\\])/g, '$1').replace(/\\n/g, ' ')
    }
    return last && last.trim() ? last : null
}

function truncate(text: string): string {
    return text.length > MAX_DETAIL_LENGTH ? `${text.slice(0, MAX_DETAIL_LENGTH).trimEnd()}…` : text
}

export function formatChatError(message: string): DisplayedChatError {
    const prefixed = message.startsWith(GENERATION_FAILED_PREFIX)
    const body = prefixed
        ? message.slice(GENERATION_FAILED_PREFIX.length).replace(/^[:.]\s*/, '')
        : message

    const looksStructured = /[{[]/.test(body)
    const extracted = looksStructured ? extractNestedMessage(body) : null

    if (extracted) {
        return {
            title: prefixed ? GENERATION_FAILED_PREFIX : 'Something went wrong',
            detail: truncate(extracted),
        }
    }
    if (!prefixed) return { title: truncate(body), detail: null }
    return { title: GENERATION_FAILED_PREFIX, detail: body ? truncate(body) : null }
}
