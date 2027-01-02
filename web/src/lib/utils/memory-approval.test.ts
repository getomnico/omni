import { describe, expect, it } from 'vitest'
import { approvalMemoryId, describeMemoryApproval } from './memory-approval'

const call = (tool_name: string, tool_input: Record<string, unknown>) => ({
    approval_id: 'a',
    tool_call_id: 't',
    tool_name,
    tool_input,
    review_reason: null,
    can_always_allow: false,
})
const ENTRY = { subject: 'Report format', content: 'Use tables.' }

describe('describeMemoryApproval', () => {
    it('shows everything a new entry will say', () => {
        const content = 'Send reports to Mira. '.repeat(40)
        const input = { subject: 'Reports', content, kind: 'core', expires_at: '2027-03-01' }
        const { action, details } = describeMemoryApproval(call('save_memory', input), null)
        expect(action).toBe('remember “Reports”')
        expect(details.inline).toEqual([
            { label: 'Used', value: 'in every chat' },
            { label: 'Keep until', value: '2027-03-01' },
        ])
        expect(details.long).toEqual([{ label: 'Text', value: content, alwaysOpen: true }])
    })

    it('names the entry that a change replaces', () => {
        const input = { id: 'x', subject: 'Slides', content: 'Use slides.', kind: 'note' }
        const { action, details } = describeMemoryApproval(call('save_memory', input), ENTRY)
        expect(action).toBe('change the memory “Report format”')
        expect(details.inline[0]).toEqual({ label: 'New title', value: 'Slides' })
    })

    it('shows what a deletion removes instead of its id', () => {
        const approval = call('delete_memory', { id: 'x' })
        const { action, details } = describeMemoryApproval(approval, ENTRY)
        expect(action).toBe('forget “Report format”')
        expect(details.inline).toEqual([])
        expect(details.long[0].value).toBe('Use tables.')
        expect(describeMemoryApproval(approval, null).details.inline).toEqual([
            { label: 'Memory', value: 'x' },
        ])
    })
})

it('finds the entry a call is about', () => {
    expect(approvalMemoryId(call('delete_memory', { id: 'x' }))).toBe('x')
    expect(approvalMemoryId(call('save_memory', { id: '' }))).toBeNull()
    expect(approvalMemoryId(call('gmail__delete', { id: 'x' }))).toBeNull()
})
