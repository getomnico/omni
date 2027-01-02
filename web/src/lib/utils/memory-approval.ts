import type { Memory } from '$lib/types/memory'
import type { ApprovalRequiredItem } from '$lib/types/message'
import type { CompactApproval } from '$lib/utils/approval-display'
import { DELETE_MEMORY_TOOL_NAME, SAVE_MEMORY_TOOL_NAME } from '$lib/utils/memory-tool'

/** The parts of an entry that an approval card needs. */
export type MemoryInApproval = Pick<Memory, 'subject' | 'content'>

const KIND_LABELS: Record<string, string> = { core: 'in every chat', note: 'when needed' }

const text = (value: unknown) => (typeof value === 'string' && value.trim() ? value : null)

export function isMemoryApproval(approval: ApprovalRequiredItem): boolean {
    return [SAVE_MEMORY_TOOL_NAME, DELETE_MEMORY_TOOL_NAME].includes(approval.tool_name)
}

/** The entry that a call changes or deletes, unless it makes a new one. */
export function approvalMemoryId(approval: ApprovalRequiredItem): string | null {
    return isMemoryApproval(approval) ? text(approval.tool_input.id) : null
}

export function describeMemoryApproval(
    approval: ApprovalRequiredItem,
    entry: MemoryInApproval | null,
): { action: string; details: CompactApproval } {
    const input = approval.tool_input
    const id = approvalMemoryId(approval)
    const details: CompactApproval = { inline: [], long: [] }
    if (id && !entry) details.inline.push({ label: 'Memory', value: id })

    if (approval.tool_name === DELETE_MEMORY_TOOL_NAME) {
        if (entry) {
            details.long.push({ label: 'Saved text', value: entry.content, alwaysOpen: true })
        }
        return { action: entry ? `forget “${entry.subject}”` : 'forget a memory', details }
    }

    const subject = text(input.subject)
    if (id && subject && subject !== entry?.subject) {
        details.inline.push({ label: 'New title', value: subject })
    }
    const kind = text(input.kind)
    if (kind) details.inline.push({ label: 'Used', value: KIND_LABELS[kind] ?? kind })
    const expiry = text(input.expires_at)
    if (expiry) details.inline.push({ label: 'Keep until', value: expiry })
    const content = text(input.content)
    if (content) {
        details.long.push({ label: id ? 'New text' : 'Text', value: content, alwaysOpen: true })
    }
    if (id)
        return {
            action: entry ? `change the memory “${entry.subject}”` : 'change a memory',
            details,
        }
    return { action: subject ? `remember “${subject}”` : 'remember something', details }
}
