import { z } from 'zod'
import type {
    CitationsDelta,
    ContentBlockParam,
    TextBlockParam,
    TextDelta,
    ToolResultBlockParam,
    ToolUseBlock,
} from '@anthropic-ai/sdk/resources/messages'

const endOfStreamPayload = z.object({
    reason: z.enum([
        'completed',
        'stopped',
        'approval_required',
        'oauth_required',
        'no_new_message',
    ]),
})

export type EndOfStreamReason = z.infer<typeof endOfStreamPayload>['reason']

/**
 * The reason omni-ai gives for ending a stream. Terminal events that the test
 * replay shim writes carry plain text instead of a JSON payload, and have none.
 */
export function endOfStreamReason(data: string): EndOfStreamReason | null {
    let payload: unknown
    try {
        payload = JSON.parse(data)
    } catch {
        return null
    }
    const parsed = endOfStreamPayload.safeParse(payload)
    return parsed.success ? parsed.data.reason : null
}

/**
 * Maps a provider content-block index to the position of the block it created
 * in the streamed message. Providers count every block they stream, including
 * thinking blocks the chat never keeps, so the index is not an array position:
 * a message that opens with a thinking block streams its first tool call at
 * index 1 while the client holds it at position 0.
 */
export type StreamedBlockSlots = Map<number, number>

export type StreamedAssistantBlock = ToolUseBlock | TextBlockParam | TextDelta | CitationsDelta

export class StreamedBlockMismatchError extends Error {
    constructor(blockType: StreamedAssistantBlock['type'], index: number) {
        super(`Streamed ${blockType} for content block ${index} does not target a text block`)
        this.name = 'StreamedBlockMismatchError'
    }
}

function newTextBlock(block: TextBlockParam | TextDelta | CitationsDelta): TextBlockParam {
    switch (block.type) {
        case 'text':
            return {
                type: 'text',
                text: block.text,
                citations: block.citations ? [...block.citations] : undefined,
            }
        case 'text_delta':
            return { type: 'text', text: block.text }
        case 'citations_delta':
            return { type: 'text', text: '', citations: [block.citation] }
    }
}

function mergeIntoTextBlock(
    existing: TextBlockParam,
    block: TextBlockParam | TextDelta | CitationsDelta,
): TextBlockParam {
    switch (block.type) {
        case 'text':
            return {
                ...existing,
                text: existing.text + block.text,
                citations: block.citations
                    ? [...(existing.citations ?? []), ...block.citations]
                    : existing.citations,
            }
        case 'text_delta':
            return { ...existing, text: existing.text + block.text }
        case 'citations_delta':
            return { ...existing, citations: [...(existing.citations ?? []), block.citation] }
    }
}

/**
 * Applies one streamed block event of the active assistant message and returns
 * the new content. `slots` must be scoped to that message (cleared on
 * `message_start`) and is updated in place.
 */
export function applyStreamedAssistantBlock(
    content: readonly ContentBlockParam[],
    block: StreamedAssistantBlock,
    index: number,
    slots: StreamedBlockSlots,
): ContentBlockParam[] {
    const next = [...content]

    if (block.type === 'tool_use') {
        // Each time the accumulated input JSON parses, the whole call is sent
        // again; it must update the call it belongs to, never add a second one.
        const existingIndex = next.findIndex(
            (candidate) => candidate.type === 'tool_use' && candidate.id === block.id,
        )
        if (existingIndex !== -1) {
            const existing = next[existingIndex]
            if (existing.type === 'tool_use') {
                next[existingIndex] = { ...existing, input: block.input }
            }
            return next
        }
        slots.set(index, next.length)
        next.push({ type: 'tool_use', id: block.id, name: block.name, input: block.input })
        return next
    }

    const slot = slots.get(index)
    if (slot === undefined) {
        slots.set(index, next.length)
        next.push(newTextBlock(block))
        return next
    }

    const existing = next[slot]
    if (existing?.type !== 'text') {
        throw new StreamedBlockMismatchError(block.type, index)
    }
    next[slot] = mergeIntoTextBlock(existing, block)
    return next
}

/**
 * Adds a tool result to a tool-result row, replacing the result already held
 * for the same call. A stream replayed after a reload or reconnect resends the
 * results that the row loaded from the database already contains.
 */
export function upsertToolResult(
    content: readonly ContentBlockParam[],
    result: ToolResultBlockParam,
): ContentBlockParam[] {
    const existingIndex = content.findIndex(
        (block) => block.type === 'tool_result' && block.tool_use_id === result.tool_use_id,
    )
    if (existingIndex === -1) return [...content, result]
    return content.map((block, blockIndex) => (blockIndex === existingIndex ? result : block))
}
