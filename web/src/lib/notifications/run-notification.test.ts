import { describe, expect, it } from 'vitest'
import { runNotification } from './run-notification'

describe('runNotification', () => {
    it('says nothing about a run the user stopped', () => {
        expect(runNotification({ chatId: 'c1', title: 'Plan', outcome: 'stopped' })).toBeNull()
    })

    it('uses the chat title and names what happened', () => {
        expect(runNotification({ chatId: 'c1', title: 'Plan', outcome: 'needs_input' })).toEqual({
            chatId: 'c1',
            title: 'Plan',
            body: 'Omni needs your input to continue.',
        })
    })

    it('names an untitled chat', () => {
        expect(runNotification({ chatId: 'c1', title: null, outcome: 'completed' })?.title).toBe(
            'New chat',
        )
    })
})
