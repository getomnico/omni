import { describe, expect, it } from 'vitest'
import { describeChatError } from './chat-provider-error'

describe('describeChatError', () => {
    it('explains a 402 as out of credits and keeps the raw text as details', () => {
        const raw = "Failed to generate response: 402 RESOURCE_EXHAUSTED. {'error': {'code': 402}}"
        const result = describeChatError(raw, { provider: 'gemini', statusCode: 402 })
        expect(result.title).toBe('The model provider rejected the request')
        expect(result.description).toBe(
            'The Google Gemini account is out of credits. Add credits or pick another model.',
        )
        expect(result.details?.startsWith('402 RESOURCE_EXHAUSTED')).toBe(true)
    })

    it('recognises an invalid key without a status code', () => {
        const result = describeChatError('Failed to generate response: invalid x-api-key', {
            provider: 'anthropic',
        })
        expect(result.description).toContain('Anthropic account did not accept the API key')
    })

    it('keeps messages the server already wrote for people', () => {
        const result = describeChatError('The response reached the output limit.')
        expect(result.title).toBe('The response reached the output limit.')
        expect(result.details).toBeNull()
    })

    it('falls back to a generic title for unknown provider failures', () => {
        const result = describeChatError('Failed to generate response: boom')
        expect(result.title).toBe('Something went wrong while generating a response')
        expect(result.description).toBeNull()
        expect(result.details).toBe('boom')
    })
})
