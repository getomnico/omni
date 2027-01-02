import type { SourceType } from '$lib/types'
import type { ApprovalRequiredItem } from '$lib/types/message'
import { ASK_USER_TOOL_NAME } from '$lib/types/question'
import { CHANGE_SETTING_TOOL_NAME } from '$lib/types/setting-change'
import { getSourceDisplayName } from '$lib/utils/icons'

export type ApprovalInputDisplayField = {
    label: string
    value: string
    /** Can't be folded away, whatever its length. */
    alwaysOpen?: boolean
}

const CONTENT_KEYS = new Set(['body', 'comment', 'content', 'description', 'message', 'text'])
const MAX_INLINE_LENGTH = 60

/** The calls whose step says that it needs approval. A question has its own row. */
export function approvalsShownOnSteps(pending: ApprovalRequiredItem[]): ApprovalRequiredItem[] {
    return pending.filter((approval) => approval.tool_name !== ASK_USER_TOOL_NAME)
}

/** The calls that share the general approval card. A settings change has its own card. */
export function approvalsOnGeneralCard(pending: ApprovalRequiredItem[]): ApprovalRequiredItem[] {
    return approvalsShownOnSteps(pending).filter(
        (approval) => approval.tool_name !== CHANGE_SETTING_TOOL_NAME,
    )
}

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
    // Short inputs, shown together on one line under the action.
    inline: ApprovalInputDisplayField[]
    // Long text and nested values, each shown as a preview that opens in place.
    long: ApprovalInputDisplayField[]
}

// Every input has to be reachable from the card: the user is approving all of it.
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
    return { inline, long }
}

/** One line that tells an always-allowed action's example apart from others of the same tool. */
export function exampleText(input: Record<string, unknown>): string {
    const { inline, long } = compactApproval(input)
    return [...inline, ...long]
        .map((field) => `${field.label}: ${field.value.replace(/\s+/g, ' ')}`)
        .join(' · ')
}

const SHORT_TEXT_MAX_LINES = 4
const SHORT_TEXT_MAX_CHARS = 320

// Short text starts open, so it can be read without a click before approving.
export function startsOpen(text: string): boolean {
    return text.split('\n').length <= SHORT_TEXT_MAX_LINES && text.length <= SHORT_TEXT_MAX_CHARS
}

/** The connector a tool belongs to, from `source_type` or its `connector__action` name. */
export function approvalSourceType(approval: ApprovalRequiredItem): string | null {
    if (approval.source_type) return approval.source_type
    return approval.tool_name.includes('__') ? approval.tool_name.split('__')[0] : null
}
