import { describe, expect, it } from 'vitest'
import type { MessageContent, ToolMessageContent } from '$lib/types/message'
import {
    formatDuration,
    groupedToolSummary,
    groupToolCallContent,
    isToolCallComplete,
    isToolCallFailed,
    partitionStreamingWork,
    splitToolCallContent,
    type ToolCallDisplayItem,
} from './tool-call-display'

function tool(
    id: string,
    name: string,
    batchId: string,
    input: Record<string, unknown> = {},
): ToolMessageContent {
    return {
        id: 0,
        type: 'tool',
        status: 'running',
        batchId,
        toolUse: { id, name, input },
    }
}

describe('tool call display helpers', () => {
    it('groups same-type calls emitted in one assistant iteration', () => {
        const content: MessageContent = [
            tool('search-1', 'search', 'assistant-1', { query: 'alpha' }),
            tool('search-2', 'search', 'assistant-1', { query: 'beta' }),
            tool('bash-1', 'run_bash', 'assistant-1', { command: 'pwd' }),
        ]

        const items = groupToolCallContent(content)

        expect(items).toHaveLength(2)
        expect(items[0]).toMatchObject({ type: 'tools', group: { toolName: 'search' } })
        expect(items[0].type === 'tools' && items[0].group.messages).toHaveLength(2)
        expect(items[1]).toMatchObject({ type: 'tools', group: { toolName: 'run_bash' } })
    })

    it('groups consecutive same-type calls from later iterations', () => {
        const content: MessageContent = [
            tool('bash-1', 'run_bash', 'assistant-1'),
            tool('bash-2', 'run_bash', 'assistant-2'),
            tool('bash-3', 'run_bash', 'assistant-3'),
        ]

        const items = groupToolCallContent(content)

        expect(items).toHaveLength(1)
        expect(items[0].type === 'tools' && items[0].group.messages).toHaveLength(3)
    })

    it('keeps same-type calls separate when another call or text sits between them', () => {
        const content: MessageContent = [
            tool('search-1', 'search', 'assistant-1'),
            tool('bash-1', 'run_bash', 'assistant-2'),
            tool('search-2', 'search', 'assistant-3'),
            { id: 3, type: 'text', text: 'Checking more.' },
            tool('search-3', 'search', 'assistant-4'),
        ]

        expect(groupToolCallContent(content)).toHaveLength(5)
    })

    it('puts only text after the final tool into the final response', () => {
        const content: MessageContent = [
            { id: 0, type: 'text', text: 'I will look this up.' },
            tool('search-1', 'search', 'assistant-1'),
            { id: 2, type: 'text', text: 'Here is the answer.' },
        ]

        const parts = splitToolCallContent(content)

        expect(parts.work).toHaveLength(2)
        expect(parts.response).toEqual([{ id: 2, type: 'text', text: 'Here is the answer.' }])
    })

    it('keeps widgets with the response, wherever they fall after the last working tool', () => {
        const widget = {
            ...tool('widget-1', 'render_widget', 'assistant-2'),
            status: 'completed' as const,
        }
        const content: MessageContent = [
            tool('search-1', 'search', 'assistant-1'),
            { id: 1, type: 'text', text: 'Volume is up.' },
            widget,
            { id: 3, type: 'text', text: 'Billing is slipping most.' },
        ]

        const parts = splitToolCallContent(content)

        expect(parts.work).toHaveLength(1)
        expect(parts.response.map((block) => block.type)).toEqual(['text', 'tool', 'text'])
    })

    it('leaves failed widgets in the work log', () => {
        const failed = {
            ...tool('widget-1', 'render_widget', 'assistant-1'),
            status: 'failed' as const,
        }
        const content: MessageContent = [failed, { id: 1, type: 'text', text: 'Done.' }]

        const parts = splitToolCallContent(content)

        expect(parts.work).toEqual([failed])
        expect(parts.response).toHaveLength(1)
    })

    it('recognizes empty tool results as complete', () => {
        const message = tool('search-1', 'search', 'assistant-1')
        expect(isToolCallComplete(message)).toBe(false)
        expect(isToolCallComplete({ ...message, status: 'completed' })).toBe(true)
        expect(isToolCallComplete({ ...message, status: 'failed' })).toBe(true)
    })

    it('uses failed as the only failure state', () => {
        const message = tool('search-1', 'search', 'assistant-1')
        expect(isToolCallFailed(message)).toBe(false)
        expect(isToolCallFailed({ ...message, status: 'failed' })).toBe(true)
    })

    it('formats elapsed work time compactly', () => {
        const start = new Date('2026-01-01T00:00:00.000Z')
        expect(formatDuration(start, new Date('2026-01-01T00:00:01.000Z'))).toBe('1s')
        expect(formatDuration(start, new Date('2026-01-01T00:01:10.000Z'))).toBe('1m 10s')
        expect(formatDuration(start, new Date('2026-01-01T01:00:00.000Z'))).toBe('1h')
    })
})

describe('partitionStreamingWork', () => {
    function groupItem(
        id: string,
        name: string,
        status: ToolMessageContent['status'] = 'completed',
    ): Extract<ToolCallDisplayItem, { type: 'tools' }> {
        return {
            type: 'tools',
            group: {
                key: `${id}:${name}`,
                toolName: name,
                messages: [{ ...tool(id, name, `assistant-${id}`, {}), status }],
            },
        }
    }

    function textItem(text: string): Extract<ToolCallDisplayItem, { type: 'text' }> {
        return { type: 'text', block: { id: 0, type: 'text', text } }
    }

    it('does not collapse while there are up to four tool groups', () => {
        const items = [
            groupItem('g1', 'search'),
            groupItem('g2', 'read_document'),
            groupItem('g3', 'search'),
            groupItem('g4', 'run_bash'),
        ]

        const partition = partitionStreamingWork(items, true)

        expect(partition.collapseActive).toBe(false)
        expect(partition.visible).toBe(items)
        expect(partition.collapsed).toHaveLength(0)
        expect(partition.previousStepsCount).toBe(0)
    })

    it('collapses everything before the three latest steps, counting completed groups', () => {
        const items = [
            textItem('First narration.'),
            groupItem('g1', 'search'),
            textItem('Between one and two.'),
            groupItem('g2', 'search'),
            groupItem('g3', 'read_document'),
            textItem('Leading into the final rounds.'),
            groupItem('g4', 'search'),
            groupItem('g5', 'run_bash'),
            groupItem('g6', 'search'),
        ]

        const partition = partitionStreamingWork(items, true)

        expect(partition.collapseActive).toBe(true)
        expect(partition.previousStepsCount).toBe(3)
        expect(partition.collapsed).toEqual([
            textItem('First narration.'),
            groupItem('g1', 'search'),
            textItem('Between one and two.'),
            groupItem('g2', 'search'),
            groupItem('g3', 'read_document'),
            textItem('Leading into the final rounds.'),
        ])
        expect(partition.visible).toEqual([
            groupItem('g4', 'search'),
            groupItem('g5', 'run_bash'),
            groupItem('g6', 'search'),
        ])
    })

    it('keeps narrations of the latest steps visible alongside the running group', () => {
        const items = [
            groupItem('g1', 'search'),
            groupItem('g2', 'search'),
            groupItem('g3', 'search'),
            groupItem('g4', 'read_document'),
            textItem('Checking the file now.'),
            groupItem('g5', 'read_file', 'running'),
        ]

        const partition = partitionStreamingWork(items, true)

        expect(partition.collapseActive).toBe(true)
        expect(partition.previousStepsCount).toBe(2)
        expect(partition.collapsed).toEqual([groupItem('g1', 'search'), groupItem('g2', 'search')])
        expect(partition.visible).toEqual([
            groupItem('g3', 'search'),
            groupItem('g4', 'read_document'),
            textItem('Checking the file now.'),
            groupItem('g5', 'read_file', 'running'),
        ])
    })

    it('never collapses output when the stream is not active', () => {
        const items = [
            groupItem('g1', 'search'),
            groupItem('g2', 'search'),
            groupItem('g3', 'search'),
            groupItem('g4', 'search'),
            groupItem('g5', 'search'),
        ]

        const partition = partitionStreamingWork(items, false)

        expect(partition.collapseActive).toBe(false)
        expect(partition.visible).toBe(items)
    })
})

describe('groupedToolSummary', () => {
    it('counts the calls without repeating the noun', () => {
        expect(groupedToolSummary('search_people', 3, true, null, 'Searched people')).toBe(
            'Ran 3 people searches',
        )
        expect(groupedToolSummary('fetch_web_page', 2, false, null, 'Fetching web page')).toBe(
            'Fetching 2 web pages',
        )
        expect(groupedToolSummary('read_document', 4, true, null, 'Read')).toBe('Read 4 documents')
        expect(groupedToolSummary('send_email', 2, true, null, 'Sent email')).toBe('Sent 2 emails')
    })

    it('shows a blocking status next to the count', () => {
        expect(groupedToolSummary('send_email', 2, false, 'Needs approval', 'Sending email')).toBe(
            'Needs approval (2 emails)',
        )
        expect(groupedToolSummary('write_file', 3, true, 'Failed', 'Failed')).toBe(
            'Failed (3 files)',
        )
    })

    it('falls back to a multiplier for tools without a noun', () => {
        expect(groupedToolSummary('some_new_tool', 2, true, null, 'Completed')).toBe('Completed ×2')
    })
})

describe('memory calls in the response', () => {
    const save = (status: ToolMessageContent['status']): ToolMessageContent => ({
        ...tool('save-1', 'save_memory', 'assistant-1'),
        status,
        actionResult: {
            toolUseId: 'save-1',
            text:
                status === 'completed'
                    ? JSON.stringify({
                          status: 'saved',
                          created: true,
                          memory: { id: 'm1', scope: 'user', project_id: null },
                      })
                    : 'Not saved.',
        },
    })

    it('shows a memory write alongside the answer instead of in the work log', () => {
        const parts = splitToolCallContent([
            tool('search-1', 'search', 'assistant-1'),
            save('completed'),
            { id: 1, type: 'text', text: 'Done.' },
        ])

        expect(parts.work).toHaveLength(1)
        expect(parts.response.map((block) => block.type)).toEqual(['tool', 'text'])
    })

    it('keeps a failed memory write in the work log', () => {
        const parts = splitToolCallContent([save('failed'), { id: 1, type: 'text', text: 'No.' }])

        expect(parts.work).toHaveLength(1)
        expect(parts.response.map((block) => block.type)).toEqual(['text'])
    })
})
