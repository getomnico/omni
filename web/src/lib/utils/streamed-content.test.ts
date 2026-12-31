import { describe, expect, it } from 'vitest'
import type {
    ContentBlockParam,
    ToolResultBlockParam,
    ToolUseBlock,
} from '@anthropic-ai/sdk/resources/messages'
import {
    applyStreamedAssistantBlock,
    endOfStreamReason,
    StreamedBlockMismatchError,
    upsertToolResult,
    type StreamedAssistantBlock,
    type StreamedBlockSlots,
} from './streamed-content'

function toolUse(id: string, input: unknown = {}): ToolUseBlock {
    return { type: 'tool_use', id, name: 'search', input } as ToolUseBlock
}

function apply(
    events: Array<[StreamedAssistantBlock, number]>,
    slots: StreamedBlockSlots = new Map(),
    content: ContentBlockParam[] = [],
): ContentBlockParam[] {
    return events.reduce(
        (current, [block, index]) => applyStreamedAssistantBlock(current, block, index, slots),
        content,
    )
}

function toolResult(toolUseId: string, text: string): ToolResultBlockParam {
    return { type: 'tool_result', tool_use_id: toolUseId, content: [{ type: 'text', text }] }
}

describe('applyStreamedAssistantBlock', () => {
    it('keeps tool calls after a thinking block at index 0 as one block per call', () => {
        // Index 0 is a thinking block the client never stores.
        const content = apply([
            [toolUse('call-a'), 1],
            [toolUse('call-a', { query: 'first' }), 1],
            [toolUse('call-b'), 2],
            [toolUse('call-b', { query: 'second' }), 2],
        ])

        expect(content).toEqual([
            { type: 'tool_use', id: 'call-a', name: 'search', input: { query: 'first' } },
            { type: 'tool_use', id: 'call-b', name: 'search', input: { query: 'second' } },
        ])
    })

    it('routes text deltas to the block their index started, not to that array position', () => {
        const content = apply([
            [toolUse('call-a', { query: 'q' }), 1],
            [{ type: 'text', text: '' }, 2],
            [{ type: 'text_delta', text: 'Hello' }, 2],
            [{ type: 'text_delta', text: ' world' }, 2],
        ])

        expect(content).toEqual([
            { type: 'tool_use', id: 'call-a', name: 'search', input: { query: 'q' } },
            { type: 'text', text: 'Hello world', citations: undefined },
        ])
    })

    it('appends citations to the text block of their index', () => {
        const citation = {
            type: 'search_result_location',
            source: 'synthetic://doc',
            title: 'Doc',
            search_result_index: 0,
            start_block_index: 0,
            end_block_index: 0,
            cited_text: 'cited',
        } as const
        const content = apply([
            [{ type: 'text', text: '' }, 1],
            [{ type: 'text_delta', text: 'Claim' }, 1],
            [{ type: 'citations_delta', citation }, 1],
        ])

        expect(content).toEqual([{ type: 'text', text: 'Claim', citations: [citation] }])
    })

    it('starts a text block for a delta whose start event was not seen', () => {
        const content = apply([[{ type: 'text_delta', text: 'orphan' }, 3]])

        expect(content).toEqual([{ type: 'text', text: 'orphan' }])
    })

    it('keeps the slot map across calls so a resumed stream continues the same block', () => {
        const slots: StreamedBlockSlots = new Map()
        const beforeDrop = apply(
            [
                [{ type: 'text', text: '' }, 1],
                [{ type: 'text_delta', text: 'Before ' }, 1],
            ],
            slots,
        )
        const afterResume = apply([[{ type: 'text_delta', text: 'after' }, 1]], slots, beforeDrop)

        expect(afterResume).toEqual([{ type: 'text', text: 'Before after', citations: undefined }])
    })

    it('rejects a text delta aimed at a tool call', () => {
        const slots: StreamedBlockSlots = new Map()
        const content = apply([[toolUse('call-a'), 0]], slots)

        expect(() =>
            applyStreamedAssistantBlock(content, { type: 'text_delta', text: 'x' }, 0, slots),
        ).toThrow(StreamedBlockMismatchError)
    })

    it('does not mutate the content it was given', () => {
        const content: ContentBlockParam[] = [{ type: 'text', text: 'a' }]
        const slots: StreamedBlockSlots = new Map([[0, 0]])

        applyStreamedAssistantBlock(content, { type: 'text_delta', text: 'b' }, 0, slots)

        expect(content).toEqual([{ type: 'text', text: 'a' }])
    })
})

describe('endOfStreamReason', () => {
    it('reads the reason omni-ai sends', () => {
        expect(
            endOfStreamReason(
                JSON.stringify({ reason: 'no_new_message', message: 'No new user message.' }),
            ),
        ).toBe('no_new_message')
    })

    it('has no reason for payloads without one', () => {
        expect(endOfStreamReason('{}')).toBeNull()
        expect(endOfStreamReason('Stream ended')).toBeNull()
        expect(endOfStreamReason(JSON.stringify({ reason: 'something_new' }))).toBeNull()
    })
})

describe('upsertToolResult', () => {
    it('appends a result for a new call', () => {
        const content = upsertToolResult([toolResult('call-a', 'a')], toolResult('call-b', 'b'))

        expect(content).toEqual([toolResult('call-a', 'a'), toolResult('call-b', 'b')])
    })

    it('replaces a replayed result instead of duplicating it', () => {
        const content = upsertToolResult(
            [toolResult('call-a', 'old'), toolResult('call-b', 'b')],
            toolResult('call-a', 'new'),
        )

        expect(content).toEqual([toolResult('call-a', 'new'), toolResult('call-b', 'b')])
    })
})
