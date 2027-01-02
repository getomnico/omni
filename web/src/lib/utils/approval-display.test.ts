import { describe, expect, it } from 'vitest'
import type { ApprovalRequiredItem } from '$lib/types/message'
import {
    approvalsOnGeneralCard,
    approvalsShownOnSteps,
    approvalSourceType,
    compactApproval,
    exampleText,
    startsOpen,
} from './approval-display'

describe('pending approvals', () => {
    const pending = (tool_name: string): ApprovalRequiredItem => ({
        approval_id: `approval-${tool_name}`,
        tool_name,
        tool_input: {},
        tool_call_id: `call-${tool_name}`,
        review_reason: null,
        can_always_allow: false,
    })
    const all = ['ask_user_question', 'change_setting', 'save_memory'].map(pending)
    const names = (approvals: ApprovalRequiredItem[]) => approvals.map((a) => a.tool_name)

    it('marks the step of a settings change as waiting, though it has its own card', () => {
        expect(names(approvalsShownOnSteps(all))).toEqual(['change_setting', 'save_memory'])
        expect(names(approvalsOnGeneralCard(all))).toEqual(['save_memory'])
    })
})

describe('compactApproval', () => {
    it('keeps short inputs inline and the main text apart', () => {
        expect(compactApproval({ ticket_id: '4812', comment: 'Escalating.' })).toEqual({
            inline: [{ label: 'Ticket ID', value: '4812' }],
            long: [{ label: 'Comment', value: 'Escalating.' }],
        })
    })

    it('shows nested inputs in full', () => {
        const { inline, long } = compactApproval({ body: 'Hello', rows: [{ a: 1 }] })
        expect(inline).toEqual([])
        expect(long.map((field) => field.label)).toEqual(['Body', 'Rows'])
        expect(long[1].value).toContain('"a": 1')
    })

    it('has no long inputs when every input is short', () => {
        expect(compactApproval({ to: ['a@example.test'], draft: false }).long).toEqual([])
    })
})

describe('exampleText', () => {
    it('puts the short inputs first, on one line', () => {
        expect(exampleText({ body: 'Hi\nthere', project: 'SCRUM' })).toBe(
            'Project: SCRUM · Body: Hi there',
        )
    })
})

describe('startsOpen', () => {
    it('opens text of up to four short lines', () => {
        expect(startsOpen('one\ntwo\nthree\nfour')).toBe(true)
        expect(startsOpen('one\ntwo\nthree\nfour\nfive')).toBe(false)
        expect(startsOpen('x'.repeat(400))).toBe(false)
    })
})

describe('approvalSourceType', () => {
    const base = {
        approval_id: 'a',
        tool_input: {},
        tool_call_id: 't',
        review_reason: null,
        can_always_allow: false,
    }
    it('prefers the source type, then the tool name prefix', () => {
        expect(
            approvalSourceType({ ...base, tool_name: 'jira__x', source_type: 'confluence' }),
        ).toBe('confluence')
        expect(approvalSourceType({ ...base, tool_name: 'jira__x' })).toBe('jira')
        expect(approvalSourceType({ ...base, tool_name: 'search' })).toBeNull()
    })
})
