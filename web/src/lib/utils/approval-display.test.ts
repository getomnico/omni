import { describe, expect, it } from 'vitest'
import { compactApproval } from './approval-display'

describe('compactApproval', () => {
    it('quotes the main text and keeps short inputs inline', () => {
        expect(compactApproval({ ticket_id: '4812', comment: 'Escalating.' })).toEqual({
            inline: [{ label: 'Ticket ID', value: '4812' }],
            block: '"Escalating."',
        })
    })

    it('shows several long or nested inputs in full, with labels', () => {
        const { inline, block } = compactApproval({
            body: 'Hello',
            rows: [{ a: 1 }],
        })
        expect(inline).toEqual([])
        expect(block).toContain('Body:\nHello')
        expect(block).toContain('"a": 1')
    })

    it('has no block when every input is short', () => {
        expect(compactApproval({ to: ['a@example.test'], draft: false }).block).toBeNull()
    })
})
