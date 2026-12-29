import { describe, expect, it } from 'vitest'
import { mergeChatPages } from './chat-groups'

const chat = (id: string) => ({ id })

describe('mergeChatPages', () => {
    it('lists a chat once when the first page catches up with a loaded page', () => {
        // Chat 21 was loaded by scrolling; deleting a chat moved it into the first page.
        const first = ['c2', 'c3', 'c21'].map(chat)
        const more = ['c21', 'c22'].map(chat)

        expect(mergeChatPages(first, more).map((c) => c.id)).toEqual(['c2', 'c3', 'c21', 'c22'])
    })

    it('keeps a loaded page that repeats itself only once', () => {
        expect(mergeChatPages([chat('a')], ['b', 'b', 'c'].map(chat)).map((c) => c.id)).toEqual([
            'a',
            'b',
            'c',
        ])
    })
})
