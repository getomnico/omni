import type { SourceType } from '$lib/types'
import type { ApprovalRequiredItem } from '$lib/types/message'
import { getSourceDisplayName } from '$lib/utils/icons'

export type ApprovalInputDisplayField = {
    label: string
    value: string
}

const CONTENT_KEYS = new Set(['body', 'comment', 'content', 'description', 'message', 'text'])
const MAX_INLINE_LENGTH = 60

export function humanizeApprovalToken(value: string): string {
    return value
        .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
        .replace(/[_-]+/g, ' ')
        .replace(/\b\w/g, (match) => match.toUpperCase())
        .replace(/\bId\b/g, 'ID')
        .trim()
}

export function approvalActionLabel(toolName: string): string {
    const actionName = toolName.split('__').slice(1).join('__') || toolName
    return humanizeApprovalToken(actionName).toLowerCase()
}

/** A connector tool as a sentence, e.g. "Add or edit jira issue comment in Jira". */
export function connectorActionTitle(toolName: string): string {
    const label = approvalActionLabel(toolName)
    const title = label.charAt(0).toUpperCase() + label.slice(1)
    if (!toolName.includes('__')) return title
    const connector = toolName.split('__')[0]
    return `${title} in ${getSourceDisplayName(connector as SourceType) || connector}`
}

function isApprovalRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isScalar(value: unknown): boolean {
    return value === null || ['string', 'number', 'boolean'].includes(typeof value)
}

function formatApprovalDisplayValue(value: unknown): string {
    if (value === null || value === undefined) return 'Not provided'
    if (typeof value === 'boolean') return value ? 'Yes' : 'No'
    if (typeof value === 'number') return String(value)
    if (typeof value === 'string') return value || 'Not provided'
    if (Array.isArray(value)) {
        if (value.length === 0) return 'None'
        if (value.every(isScalar)) return value.map(formatApprovalDisplayValue).join(', ')
        return `${value.length} ${value.length === 1 ? 'item' : 'items'}`
    }
    if (isApprovalRecord(value)) {
        const entries = Object.entries(value).filter(([, entryValue]) => entryValue !== undefined)
        if (entries.length === 0) return 'None'
        return entries
            .slice(0, 4)
            .map(
                ([key, entryValue]) =>
                    `${humanizeApprovalToken(key)}: ${formatApprovalDisplayValue(entryValue)}`,
            )
            .join(' · ')
    }
    return String(value)
}

export type CompactApproval = {
    // Short inputs, shown on the same line as the action.
    inline: ApprovalInputDisplayField[]
    // Long text and nested values, shown in full in a block underneath.
    block: string | null
}

// Every input has to be visible in one of the two places: the user is approving all of it.
export function compactApproval(input: ApprovalRequiredItem['tool_input']): CompactApproval {
    const inline: ApprovalInputDisplayField[] = []
    const long: ApprovalInputDisplayField[] = []
    for (const [key, value] of Object.entries(input)) {
        if (value === undefined) continue
        const label = humanizeApprovalToken(key)
        const nested = !(isScalar(value) || (Array.isArray(value) && value.every(isScalar)))
        const text = nested ? JSON.stringify(value, null, 2) : formatApprovalDisplayValue(value)
        const isLong =
            nested ||
            CONTENT_KEYS.has(key.toLowerCase()) ||
            text.includes('\n') ||
            text.length > MAX_INLINE_LENGTH
        ;(isLong ? long : inline).push({ label, value: text })
    }

    if (long.length === 0) return { inline, block: null }
    const block =
        long.length === 1
            ? `"${long[0].value}"`
            : long.map((field) => `${field.label}:\n${field.value}`).join('\n\n')
    return { inline, block }
}
