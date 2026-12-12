import { describe, expect, it } from 'vitest'
import {
    parseSubagentEvent,
    type SubagentEventType,
    type SubagentRunView,
} from '$lib/types/subagent'
import {
    applySubagentEvent,
    delegateLabel,
    delegateMeta,
    mergeSubagentRuns,
    messageText,
    settleSubagentRun,
    subagentLineText,
    type LiveSubagent,
} from './subagents'

const start = new Date('2026-01-01T10:00:00Z')

function replay(events: [SubagentEventType, object][]): Record<string, LiveSubagent> {
    return events.reduce<Record<string, LiveSubagent>>(
        (live, [type, data]) =>
            applySubagentEvent(
                live,
                parseSubagentEvent(
                    type,
                    JSON.stringify({ run_id: 'run-1', tool_call_id: 'call-1', ...data }),
                ),
                start,
            ),
        {},
    )
}

const started: [SubagentEventType, object] = [
    'subagent_started',
    { task_index: 0, title: 'Acme', model_name: 'model-a' },
]
const searchCall: [SubagentEventType, object] = [
    'subagent_step',
    { kind: 'tool_call', tool_use_id: 't1', tool_name: 'search', summary: 'Acme renewal' },
]

function storedRun(overrides: Partial<SubagentRunView>): SubagentRunView {
    return {
        runId: 'run-1',
        toolCallId: 'call-1',
        taskIndex: 0,
        title: 'Acme',
        modelName: 'Model A',
        status: 'running',
        error: null,
        report: null,
        tokens: 0,
        sourceCount: 0,
        startedAt: start.toISOString(),
        endedAt: null,
        steps: [],
        ...overrides,
    }
}

describe('sub-agent progress', () => {
    it('shows the message text and that it is waiting for the main agent', () => {
        const [run] = mergeSubagentRuns(
            [],
            replay([
                started,
                [
                    'subagent_step',
                    {
                        kind: 'tool_call',
                        tool_use_id: 't1',
                        tool_name: 'message_main_agent',
                        summary: 'Which region?',
                    },
                ],
                ['subagent_step', { kind: 'tool_result', tool_use_id: 't1', summary: 'Sent.' }],
                [
                    'subagent_step',
                    {
                        kind: 'tool_call',
                        tool_use_id: 't2',
                        tool_name: 'wait_for_main_agent',
                        summary: '{}',
                    },
                ],
                ['subagent_message', { text: 'Use EU.' }],
            ]),
        )
        expect(messageText(run.steps[0])).toBe('Which region?')
        expect(subagentLineText(run)).toBe('Waiting for the main agent')
    })

    it('shows the current step while running', () => {
        const [run] = mergeSubagentRuns([], replay([started, searchCall]))
        expect(subagentLineText(run)).toBe('Searching for "Acme renewal"')
        expect(delegateLabel([run], 1)).toBe('Running 1 sub-agent')
    })

    it('keeps a stored finished status over replayed events', () => {
        const stored = storedRun({
            status: 'completed',
            tokens: 41_200,
            sourceCount: 9,
            endedAt: '2026-01-01T10:01:05.000Z',
        })
        const [run] = mergeSubagentRuns([stored], replay([started, searchCall]))
        expect(run.status).toBe('completed')
        expect(subagentLineText(run)).toBe('9 sources · 41k tokens')
        expect(delegateMeta([run], 0)).toBe('1:05')
    })

    it('shows a resumed sub-agent as running again', () => {
        const stored = storedRun({
            status: 'waiting_for_approval',
            endedAt: '2026-01-01T10:00:30.000Z',
        })
        const [run] = mergeSubagentRuns([stored], replay([started]))
        expect(run.status).toBe('running')
        expect(run.endedAt).toBeNull()
    })

    it('sums up the sub-agents that need attention', () => {
        const runs = [
            storedRun({ status: 'failed', error: 'The provider returned an error' }),
            storedRun({ status: 'partial', error: 'Stopped at the step limit of 15.' }),
        ]
        expect(delegateMeta(runs, 0)).toBe('1 failed · 1 cut short')
        expect(delegateLabel(runs, 2)).toBe('Ran 2 sub-agents')
        expect(subagentLineText(runs[1])).toBe('Cut short at the step limit of 15')
    })

    it('treats a sub-agent still running after its chat run ended as interrupted', () => {
        expect(settleSubagentRun(storedRun({}), true).status).toBe('failed')
        expect(settleSubagentRun(storedRun({}), false).status).toBe('running')
    })
})
