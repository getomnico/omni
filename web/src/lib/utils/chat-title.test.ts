import { describe, expect, it } from 'vitest'
import { chatDisplayTitle } from './chat-title'

describe('chatDisplayTitle', () => {
    it('prefers the chat title', () => {
        expect(chatDisplayTitle('Q2 roadmap', 'hello')).toBe('Q2 roadmap')
    })

    it('falls back to the first message, collapsed and truncated', () => {
        expect(chatDisplayTitle(null, 'do you\n see   this?')).toBe('do you see this?')
        expect(chatDisplayTitle('  ', 'x'.repeat(80))).toBe(`${'x'.repeat(60)}...`)
    })

    it('never returns an empty title', () => {
        expect(chatDisplayTitle(null, null)).toBe('New chat')
    })
})
