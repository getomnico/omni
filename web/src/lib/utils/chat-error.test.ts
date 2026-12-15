import { describe, expect, it } from 'vitest'
import { formatChatError } from './chat-error'

describe('formatChatError', () => {
    it('pulls the readable message out of a provider payload', () => {
        const result = formatChatError(
            "Failed to generate response: Error code: 401 - {'type': 'error', 'error': {'type': 'authentication_error', 'message': 'invalid x-api-key'}, 'request_id': 'req_1'}",
        )
        expect(result).toEqual({
            title: 'Failed to generate response',
            detail: 'invalid x-api-key',
        })
    })

    it('keeps a plain provider message as the detail', () => {
        const result = formatChatError('Failed to generate response: You have no credits.')
        expect(result).toEqual({
            title: 'Failed to generate response',
            detail: 'You have no credits.',
        })
    })

    it('leaves messages without the prefix alone', () => {
        expect(formatChatError('Output limit reached')).toEqual({
            title: 'Output limit reached',
            detail: null,
        })
    })

    it('truncates long unstructured detail', () => {
        const result = formatChatError(`Failed to generate response: ${'x'.repeat(500)}`)
        expect(result.detail?.length).toBeLessThanOrEqual(241)
    })
})
