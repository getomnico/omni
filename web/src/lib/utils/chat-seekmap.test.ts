import { describe, expect, it } from 'vitest'
import type { ProcessedMessage } from '$lib/types/message'
import { buildSeekmapTurns, questionPreview, replyPreview } from './chat-seekmap'

function message(key: string, role: 'user' | 'assistant', ...texts: string[]): ProcessedMessage {
    return {
        id: 0,
        sourceMessageIds: [key],
        renderKey: key,
        origMessageId: key,
        role,
        content: texts.map((text, id) => ({ id, type: 'text', text })),
    }
}

describe('chat seekmap', () => {
    it('groups each question with its replies', () => {
        const turns = buildSeekmapTurns([
            message('a', 'assistant', 'greeting'),
            message('q1', 'user', 'first'),
            message('r1', 'assistant', 'one'),
            message('q2', 'user', 'second'),
        ])
        expect(turns.map((turn) => [turn.key, turn.replies.length])).toEqual([
            ['q1', 1],
            ['q2', 0],
        ])
    })

    it('shows markdown replies as plain text', () => {
        const [turn] = buildSeekmapTurns([
            message('q', 'user', 'line one\nline two'),
            message(
                'r',
                'assistant',
                '## Title\n\nSome **bold** and `code`, a [link](https://example.com).\n\n- one\n- two\n\n| a | b |\n| - | - |\n| 1 | 2 |',
            ),
        ])
        expect(questionPreview(turn)).toBe('line one line two')
        expect(replyPreview(turn, (text) => text)).toBe(
            'Title Some bold and code, a link. one two a b 1 2',
        )
    })

    it('has no reply preview until there is text', () => {
        const [turn] = buildSeekmapTurns([message('q', 'user')])
        expect(questionPreview(turn)).toBe('Attachment')
        expect(replyPreview(turn, (text) => text)).toBeNull()
    })
})
